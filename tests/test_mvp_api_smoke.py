from fastapi.testclient import TestClient

from app.main import app


def test_api_health_and_protected_routes():
    with TestClient(app) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert response.json()["status"] == "Running"
        assert client.get("/openapi.json").status_code == 200
        assert client.get("/documents/").status_code == 401
        assert client.get("/approvals/").status_code == 401
