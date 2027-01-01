import csv
import hashlib
import io
import uuid
from datetime import datetime, timezone
from pathlib import Path
from pypdf import PdfReader
from docx import Document
from app.core.config import settings
from app.services.store import connect


def extract(filename: str, data: bytes):
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        return [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
    if ext == ".docx":
        doc = Document(io.BytesIO(data))
        return [(None, "\n".join(p.text for p in doc.paragraphs))]
    if ext == ".csv":
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        return [(None, "\n".join(" | ".join(row) for row in rows))]
    if ext in (".txt", ".md"):
        return [(None, data.decode("utf-8-sig"))]
    raise ValueError("Supported formats: PDF, DOCX, CSV, TXT, and MD")


def split_text(text: str):
    words = text.split()
    size = max(100, settings.chunk_size // 5)
    overlap = min(size - 1, settings.chunk_overlap // 5)
    for start in range(0, len(words), size - overlap):
        piece = " ".join(words[start:start + size]).strip()
        if piece:
            yield piece


def ingest(tenant_id: str, filename: str, data: bytes):
    digest = hashlib.sha256(data).hexdigest()
    with connect() as db:
        old = db.execute("SELECT id FROM documents WHERE tenant_id=? AND sha256=?", (tenant_id, digest)).fetchone()
        if old:
            return old["id"], False
    pages = extract(filename, data)
    if not any(text.strip() for _, text in pages):
        raise ValueError("No extractable text found in this document")
    doc_id, now = str(uuid.uuid4()), datetime.now(timezone.utc).isoformat()
    path = Path(settings.upload_dir) / tenant_id
    path.mkdir(parents=True, exist_ok=True)
    (path / doc_id).write_bytes(data)
    vector_chunks = []
    with connect() as db:
        db.execute("INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?)", (doc_id, tenant_id, filename, digest, "indexing", now))
        ordinal = 0
        for page, text in pages:
            for piece in split_text(text):
                chunk_id = str(uuid.uuid4())
                db.execute("INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?)", (chunk_id, doc_id, tenant_id, page, ordinal, piece))
                db.execute("INSERT INTO chunks_fts VALUES (?, ?, ?)", (chunk_id, tenant_id, piece))
                vector_chunks.append({"chunk_id": chunk_id, "document_id": doc_id, "tenant_id": tenant_id, "document": filename, "page": page, "text": piece})
                ordinal += 1
    try:
        from app.services.vector_store import upsert_chunks
        upsert_chunks(vector_chunks)
    except Exception as exc:
        raise RuntimeError("Document text was saved, but vector indexing failed. Retry indexing after checking Qdrant and the embedding model.") from exc
    with connect() as db:
        db.execute("UPDATE documents SET status='indexed' WHERE id=? AND tenant_id=?", (doc_id, tenant_id))
    return doc_id, True
