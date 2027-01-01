import re
import logging
from app.services.store import connect
from app.services.vector_store import semantic_search

logger = logging.getLogger(__name__)

STOP_WORDS = {"about", "after", "again", "all", "and", "are", "can", "could", "does", "for", "from", "have", "how", "in", "into", "is", "it", "list", "me", "please", "say", "the", "their", "this", "what", "when", "where", "which", "who", "why", "with", "would", "you", "your"}
ALIASES = {"resume": {"resume", "cv", "curriculum", "vitae"}, "cv": {"resume", "cv", "curriculum", "vitae"}}


def keyword_retrieve(tenant_id: str, query: str, limit: int = 5):
    terms = [w for w in re.findall(r"[^\W_]+", query.lower()) if len(w) > 2 and w not in STOP_WORDS][:12]
    if not terms:
        return []
    with connect() as db:
        rows = []
        query_terms = set(terms)
        for term in terms:
            query_terms.update(ALIASES.get(term, set()))
        matching_doc_ids = []
        for doc in db.execute("SELECT id,name FROM documents WHERE tenant_id=?", (tenant_id,)).fetchall():
            name_terms = set(re.findall(r"[^\W_]+", doc["name"].lower()))
            if name_terms & query_terms:
                matching_doc_ids.append(doc["id"])
        if matching_doc_ids:
            marks = ",".join("?" for _ in matching_doc_ids)
            rows = db.execute(f"SELECT c.*, d.name FROM chunks c JOIN documents d ON d.id=c.document_id WHERE c.tenant_id=? AND c.document_id IN ({marks}) ORDER BY c.ordinal LIMIT ?", (tenant_id, *matching_doc_ids, max(limit, min(len(matching_doc_ids) * 4, 12)))).fetchall()
        expression = " OR ".join('"' + t.replace('"', '') + '"' for t in terms)
        if not rows:
            try:
                rows = db.execute("SELECT c.*, d.name, bm25(chunks_fts) AS relevance FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.chunk_id JOIN documents d ON d.id=c.document_id WHERE chunks_fts.tenant_id=? AND chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT 100", (tenant_id, expression)).fetchall()
            except Exception:
                rows = []
        if len(rows) < limit and not matching_doc_ids:
            extra = db.execute("SELECT c.*, d.name FROM chunks c JOIN documents d ON d.id=c.document_id WHERE c.tenant_id=? LIMIT 500", (tenant_id,)).fetchall()
            seen = {r["id"] for r in rows}
            rows += [r for r in extra if r["id"] not in seen]
        scored = []
        for row in rows:
            text = row["text"].lower()
            lexical = sum(min(text.count(t), 5) for t in terms)
            title_match = any(t in set(re.findall(r"[^\W_]+", row["name"].lower())) for t in query_terms)
            if lexical or title_match:
                rank = row["relevance"] if "relevance" in row.keys() else 0
                score = lexical + (2 if title_match else 0) + max(0, -float(rank))
                scored.append((score, row))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [{"chunk_id": r["id"], "document_id": r["document_id"], "document": r["name"], "page": r["page"], "text": r["text"], "score": s} for s, r in scored[:limit]]


def retrieve(tenant_id: str, query: str, limit: int = 5):
    keyword = keyword_retrieve(tenant_id, query, limit=limit * 2)
    try:
        semantic = semantic_search(tenant_id, query, limit=limit * 4)
    except Exception:
        logger.exception("Semantic retrieval failed; returning keyword matches")
        return keyword[:limit]

    ranked: dict[str, dict] = {}
    # Reciprocal rank fusion combines BM25/title matches and vector similarity
    # without assuming their score ranges are directly comparable.
    for source in (keyword, semantic):
        for rank, item in enumerate(source, start=1):
            chunk_id = item["chunk_id"]
            if chunk_id not in ranked:
                ranked[chunk_id] = {**item, "score": 0.0}
            ranked[chunk_id]["score"] += 1 / (60 + rank)
    return sorted(ranked.values(), key=lambda item: item["score"], reverse=True)[:limit]
