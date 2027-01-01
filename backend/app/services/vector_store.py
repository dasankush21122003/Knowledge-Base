from threading import RLock
from typing import Any

from fastembed import TextEmbedding
from qdrant_client import QdrantClient, models
from app.core.config import settings

_lock = RLock()
_client: QdrantClient | None = None
_model: TextEmbedding | None = None


def reset_clients():
    """Close cached clients. Used by tests when switching local Qdrant paths."""
    global _client, _model
    with _lock:
        if _client is not None:
            _client.close()
        _client = None
        _model = None


def client() -> QdrantClient:
    global _client
    with _lock:
        if _client is None:
            if settings.qdrant_url:
                _client = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None, timeout=10)
            else:
                _client = QdrantClient(path=settings.qdrant_path)
        return _client


def embedding_model() -> TextEmbedding:
    global _model
    with _lock:
        if _model is None:
            _model = TextEmbedding(model_name=settings.embedding_model, threads=settings.embedding_threads)
        return _model


def ensure_collection():
    qdrant = client()
    if not qdrant.collection_exists(settings.qdrant_collection):
        qdrant.create_collection(
            collection_name=settings.qdrant_collection,
            vectors_config=models.VectorParams(size=settings.embedding_size, distance=models.Distance.COSINE),
        )
        for field in ("tenant_id", "document_id"):
            qdrant.create_payload_index(
                collection_name=settings.qdrant_collection,
                field_name=field,
                field_schema=models.PayloadSchemaType.KEYWORD,
            )


def upsert_chunks(chunks: list[dict[str, Any]]):
    if not chunks:
        return
    ensure_collection()
    batch_size = max(1, settings.embedding_batch_size)
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start:start + batch_size]
        vectors = [vector.tolist() for vector in embedding_model().embed([item["text"] for item in batch], batch_size=batch_size)]
        points = [
            models.PointStruct(
                id=item["chunk_id"],
                vector=vector,
                payload={key: item[key] for key in ("tenant_id", "document_id", "document", "page", "text")},
            )
            for item, vector in zip(batch, vectors)
        ]
        client().upsert(collection_name=settings.qdrant_collection, points=points, wait=True)


def delete_chunks(chunk_ids: list[str]):
    if not chunk_ids:
        return
    qdrant = client()
    if qdrant.collection_exists(settings.qdrant_collection):
        qdrant.delete(
            collection_name=settings.qdrant_collection,
            points_selector=models.PointIdsList(points=chunk_ids),
            wait=True,
        )


def semantic_search(tenant_id: str, query: str, limit: int = 10):
    qdrant = client()
    if not qdrant.collection_exists(settings.qdrant_collection):
        return []
    vector = next(embedding_model().query_embed(query)).tolist()
    results = qdrant.query_points(
        collection_name=settings.qdrant_collection,
        query=vector,
        query_filter=models.Filter(
            must=[models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant_id))]
        ),
        limit=limit,
        with_payload=True,
        with_vectors=False,
    ).points
    output = []
    for point in results:
        if float(point.score or 0) < settings.semantic_min_score:
            continue
        payload = point.payload or {}
        output.append({
            "chunk_id": str(point.id),
            "document_id": payload.get("document_id", ""),
            "document": payload.get("document", ""),
            "page": payload.get("page"),
            "text": payload.get("text", ""),
            "score": float(point.score or 0),
        })
    return output
