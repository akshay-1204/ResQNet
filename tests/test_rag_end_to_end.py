import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.main import app
from app.models.models import DocumentChunk
from test_relief_status_protection import status_context


def test_document_upload_process_search_and_answer(status_context, monkeypatch, tmp_path):
    """Exercise real endpoints and pgvector with controlled provider responses."""
    db = status_context["db"]
    monkeypatch.setenv("RESQNET_DOCUMENT_STORAGE_DIRECTORY", str(tmp_path))
    vector = [1.0] + [0.0] * 2047
    from app.services.knowledge_service import create_policy_document

    monkeypatch.setattr(
        "app.api.routes.documents.create_policy_document",
        lambda db, **kwargs: create_policy_document(
            db, **kwargs, storage_root=tmp_path
        ),
    )
    def fake_document_embeddings(texts, *, profile=None, db=None):
        assert profile.provider == "NVIDIA"
        assert profile.dimensions == 2048
        return [vector for _ in texts]

    def fake_query_embedding(query, *, profile=None, db=None):
        assert profile.provider == "NVIDIA"
        assert profile.dimensions == 2048
        return vector

    monkeypatch.setattr("app.services.knowledge_service.generate_document_embeddings", fake_document_embeddings)
    monkeypatch.setattr("app.services.retrieval_service.generate_query_embedding", fake_query_embedding)
    class FakeChatModel:
        def bind(self, **kwargs):
            assert kwargs == {"temperature": 0.1, "max_tokens": 1024}
            return self

        def invoke(self, messages):
            assert messages[0]["role"] == "system"
            return SimpleNamespace(content="Controlled test answer [1].")

    monkeypatch.setattr(
        "app.services.rag_service.get_nvidia_chat_model",
        FakeChatModel,
    )
    pdf = (Path(__file__).parent / "fixtures" / "synthetic_relief_policy.pdf").read_bytes()

    with TestClient(app) as client:
        response = client.post(
            "/documents/upload",
            files={"file": ("sample.pdf", pdf, "application/pdf")},
            data={
                "document_name": "MVP test document",
                "document_type": "POLICY",
                "access_level": "INTERNAL",
                "metadata_json": json.dumps({
                    "category": "GENERAL",
                    "issuing_authority": "Synthetic test fixture",
                    "authorized_roles": ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"],
                    "scope_level": "NATIONAL",
                }),
            },
        )
        assert response.status_code == 201, response.text
        document_id = response.json()["id"]
        processed = client.post(f"/documents/{document_id}/process")
        assert processed.status_code == 200, processed.text
        assert processed.json()["chunks_created"] > 0
        versions = client.get(f"/documents/{document_id}/versions")
        assert versions.status_code == 200, versions.text
        version_id = versions.json()[0]["id"]
        activated = client.post(
            f"/documents/{document_id}/versions/{version_id}/activate"
        )
        assert activated.status_code == 200, activated.text
        assert activated.json()["active_version_id"] == version_id
        legacy_chunk = DocumentChunk(document_id=document_id, chunk_content="Legacy model text",
                                     embedding=vector, page_number=1, chunk_metadata={"embedding_model": "other-model"})
        db.add(legacy_chunk)
        db.flush()
        assert db.query(DocumentChunk).filter_by(document_id=document_id).count() > 0

        search = client.post("/rag/search", json={"query": "relief", "document_id": document_id})
        assert search.status_code == 200, search.text
        assert search.json()["total_results"] > 0
        assert all(item["document_id"] == document_id for item in search.json()["results"])
        assert all(item["chunk_id"] != legacy_chunk.id for item in search.json()["results"])

        answer = client.post("/rag/ask", json={"question": "What does this document say?", "document_id": document_id})
        assert answer.status_code == 200, answer.text
        assert answer.json()["answer"] == "Controlled test answer [1]."
        assert answer.json()["sources"][0]["document_id"] == document_id

        forbidden_upload = client.post(
            "/documents/upload",
            files={"file": ("bad.txt", b"not a supported document", "text/plain")},
            data={
                "document_name": "Bad",
                "document_type": "POLICY",
                "access_level": "INTERNAL",
            },
        )
        assert forbidden_upload.status_code == 400
