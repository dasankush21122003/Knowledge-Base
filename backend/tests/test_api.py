import pytest
from fastapi.testclient import TestClient
from app.core.config import settings
from app.main import app
from app.services.ingestion import ingest
from app.services.retrieval import retrieve
from app.services.store import init_db
from app.services.vector_store import reset_clients


@pytest.fixture(autouse=True)
def isolate_vector_store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "qdrant_url", "")
    monkeypatch.setattr(settings, "qdrant_path", str(tmp_path / "qdrant"))
    reset_clients()
    yield
    reset_clients()


def test_document_chat_tenant_isolation(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "test.db"))
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")
    with TestClient(app) as client:
        headers = {"X-Tenant-ID": "acme"}
        upload = client.post("/api/v1/documents", headers=headers, files={"file": ("policy.txt", b"Annual leave policy allows employees to carry forward five unused days.", "text/plain")})
        assert upload.status_code == 200
        doc = upload.json()
        assert doc["status"] == "indexed"
        assert client.post("/api/v1/documents", headers=headers, files={"file": ("policy-copy.txt", b"Annual leave policy allows employees to carry forward five unused days.", "text/plain")}).json()["duplicate"] is True
        assert client.get("/api/v1/documents", headers=headers).json()[0]["chunks"] == 1
        assert client.get("/api/v1/documents", headers={"X-Tenant-ID": "other"}).json() == []
        assert retrieve("other", "How do I get time away from work?") == []
        response = client.post("/api/v1/chat/stream", headers=headers, json={"question": "How many unused leave days can be carried forward?"})
        assert response.status_code == 200
        assert "event: meta" in response.text
        assert "event: token" in response.text
        assert "five unused days" in response.text
        assert "policy.txt" in response.text
        conv_id = response.text.split('"conversation_id": "')[1].split('"')[0]
        assert client.get(f"/api/v1/conversations/{conv_id}", headers=headers).status_code == 200
        assert client.get(f"/api/v1/conversations/{conv_id}", headers={"X-Tenant-ID": "other"}).status_code == 404
        assert client.delete(f"/api/v1/documents/{doc['id']}", headers={"X-Tenant-ID": "other"}).status_code == 404
        assert client.delete(f"/api/v1/documents/{doc['id']}", headers=headers).status_code == 200
        greeting = client.post("/api/v1/chat/stream", headers={"X-Tenant-ID": "new-org"}, json={"question": "Hi!"})
        assert greeting.status_code == 200
        assert "Hi! I can help you find answers" in greeting.text
        acknowledgment = client.post("/api/v1/chat/stream", headers={"X-Tenant-ID": "new-org"}, json={"question": "Now"})
        assert acknowledgment.status_code == 200
        assert "Ready. Ask a full question" in acknowledgment.text


def test_upload_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "test.db"))
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    with TestClient(app) as client:
        response = client.post("/api/v1/documents", headers={"X-Tenant-ID": "../escape"}, files={"file": ("x.txt", b"text", "text/plain")})
        assert response.status_code == 400
        response = client.post("/api/v1/documents", headers={"X-Tenant-ID": "acme"}, files={"file": ("x.exe", b"text", "application/octet-stream")})
        assert response.status_code == 415


def test_broad_resume_question_matches_document_title(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "test.db"))
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    init_db()
    ingest("resume-org", "Candidate-Resume.txt", b"Candidate has backend development experience and uses Python, FastAPI, and PostgreSQL.")
    matches = retrieve("resume-org", "Tell me about the resume")
    assert matches
    assert matches[0]["document"] == "Candidate-Resume.txt"
    assert "backend development" in matches[0]["text"]


def test_semantic_search_matches_related_words(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "test.db"))
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    init_db()
    ingest("semantic-org", "Leave-Policy.txt", b"Employees should submit vacation plans using the HR portal at least two weeks in advance.")
    matches = retrieve("semantic-org", "How do I take time away from work?")
    assert matches
    assert "vacation plans" in matches[0]["text"]
    assert retrieve("semantic-org", "Tell me about quantum fields and starships") == []
