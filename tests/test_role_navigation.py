import pytest
from pathlib import Path
import sys
from streamlit.testing.v1 import AppTest
from frontend.components.portal_access import pages_for_role
FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
if str(FRONTEND) not in sys.path:
    sys.path.insert(0, str(FRONTEND))
import services.api_client as api_client
@pytest.mark.parametrize(('role', 'required', 'forbidden'), [
    ('CITIZEN', 'My requests', 'Relief requests'),
    ('VOLUNTEER', 'My assignments', 'Human approvals'),
    ('ORGANIZATION', 'Inventory and vehicles', 'Relief requests'),
    ('NGO', 'Support offers', 'AI Supervisor'),
    ('ADMIN', 'Relief requests', 'My assignments'),
])
def test_navigation_matches_role(monkeypatch, role, required, forbidden):
    labels = pages_for_role(role)
    assert required in labels
    assert forbidden not in labels


@pytest.mark.parametrize(
    ("role", "required", "forbidden"),
    [
        ("CITIZEN", "My requests", "Relief requests"),
        ("VOLUNTEER", "My assignments", "Human approvals"),
        ("NGO", "Inventory and vehicles", "Relief requests"),
        ("ADMIN", "Relief requests", "My assignments"),
    ],
)
def test_authenticated_app_renders_role_scoped_sidebar(
    monkeypatch, role, required, forbidden,
):
    account = {
        "id": 501,
        "role": role,
        "full_name": "Synthetic navigation test actor",
        "public_reference_id": "RSQ-TEST-000501",
        "preferences": {},
    }

    def fake_request(method, path, **kwargs):
        if path == "/users/me":
            return account, None
        if path == "/citizens/me":
            return {"location": "Synthetic test location"}, None
        if path == "/volunteers/me":
            return {"verification_status": "PENDING", "availability_status": "UNAVAILABLE"}, None
        if path == "/organizations/me":
            return {"id": 1, "name": "Synthetic navigation organization", "verification_status": "PENDING"}, None
        return None, "Synthetic navigation fixture response unavailable"

    monkeypatch.setattr(api_client, "request_api", fake_request)
    monkeypatch.setattr(api_client, "get_collection", lambda path: ([], None))
    page = AppTest.from_file(str(FRONTEND / "app.py"))
    page.session_state["access_token"] = "synthetic-test-token"
    page.session_state["token"] = "synthetic-test-token"
    page.session_state["authenticated_user_id"] = account["id"]
    page.run(timeout=20)

    assert not page.exception
    navigation = next(item for item in page.sidebar.radio if item.label == "Navigate")
    assert required in navigation.options
    assert forbidden not in navigation.options


@pytest.mark.parametrize("role", ["SHELTER_MANAGER", "RELIEF_COORDINATOR", "UNKNOWN"])
def test_unconfigured_roles_have_no_public_portal_pages(role):
    assert pages_for_role(role) == ()
