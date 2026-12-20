from uuid import uuid4
from fastapi.testclient import TestClient
from app.core.dependencies import get_current_user
from app.main import app
from conftest import session_bearer_headers
from test_relief_status_protection import status_context


def test_public_applications_require_review(status_context, monkeypatch):
    ctx = status_context
    db = ctx["db"]
    suffix = uuid4().hex[:8]
    monkeypatch.setattr("app.api.routes.users.send_welcome_email", lambda *args: True)
    previous = app.dependency_overrides.pop(get_current_user, None)
    ctx["coordinator"].role = "ADMIN"
    db.flush()
    admin = session_bearer_headers(db, ctx["coordinator"])
    try:
        with TestClient(app) as client:
            base = {"full_name": "Synthetic Applicant", "password": "test-password-123"}
            volunteer = {**base, "email": f"vol-{suffix}@example.com", "phone": f"7{int(suffix,16)%1000000000:09d}", "skills": ["First Aid"]}
            rejected = client.post("/users/register-volunteer", json={**volunteer, "role": "ADMIN"})
            assert rejected.status_code == 422
            result = client.post("/users/register-volunteer", json=volunteer)
            assert result.status_code == 201, result.text
            assert result.json()["role"] == "VOLUNTEER"
            login = client.post("/users/login", json={"email": volunteer["email"], "password": volunteer["password"]})
            assert login.status_code == 200
            vh = {"Authorization": "Bearer " + login.json()["access_token"]}
            profile = client.get("/volunteers/me", headers=vh)
            assert profile.status_code == 200 and profile.json()["verification_status"] == "PENDING"
            assert client.get("/users/", headers=vh).status_code == 403
            assert client.patch(f"/volunteers/{profile.json()['id']}/verification", headers=vh, json={"verification_status": "VERIFIED"}).status_code == 403
            bypass = client.patch(f"/volunteers/{profile.json()['id']}/verification", headers=admin, json={"verification_status": "VERIFIED"})
            assert bypass.status_code == 409
            assert client.get("/volunteers/me", headers=vh).json()["verification_status"] == "PENDING"
            org = {**base, "email": f"org-{suffix}@example.com", "phone": f"8{int(suffix,16)%1000000000:09d}", "organization_name": "Synthetic NGO", "organization_address": "Test area"}
            result = client.post("/users/register-organization", json=org)
            assert result.status_code == 201, result.text
            login = client.post("/users/login", json={"email": org["email"], "password": org["password"]})
            assert login.status_code == 200
            oh = {"Authorization": "Bearer " + login.json()["access_token"]}
            record = client.get("/organizations/me", headers=oh)
            assert record.status_code == 200 and record.json()["verification_status"] == "PENDING"
            create = {"name": "Second NGO", "address": "Test area", "contact_email": org["email"], "contact_phone": org["phone"]}
            assert client.post("/organizations/", headers=oh, json=create).status_code == 403
            assert client.patch(f"/organizations/{record.json()['id']}/verification", headers=oh, json={"verification_status": "VERIFIED"}).status_code == 403
            bypass = client.patch(f"/organizations/{record.json()['id']}/verification", headers=admin, json={"verification_status": "VERIFIED"})
            assert bypass.status_code == 409
            assert client.get("/organizations/me", headers=oh).json()["verification_status"] == "PENDING"
    finally:
        if previous is not None:
            app.dependency_overrides[get_current_user] = previous
