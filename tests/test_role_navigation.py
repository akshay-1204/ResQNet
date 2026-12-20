import pytest
from frontend.components.portal_access import pages_for_role
@pytest.mark.parametrize(('role', 'required', 'forbidden'), [
    ('CITIZEN', 'My requests', 'Relief requests'),
    ('VOLUNTEER', 'My assignments', 'Human approvals'),
    ('ORGANIZATION', 'Inventory and vehicles', 'Relief requests'),
    ('NGO', 'Support offers', 'AI Supervisor'),
    ('ADMIN', 'Relief requests', 'My assignments'),
])
def test_navigation_matches_role(monkeypatch, role, required, forbidden):
    # The authenticated app owns role navigation through its sidebar radio;
    # the shared top header intentionally contains only identity and sign-out.
    labels = pages_for_role(role)
    assert required in labels
    assert forbidden not in labels


@pytest.mark.parametrize("role", ["SHELTER_MANAGER", "RELIEF_COORDINATOR", "UNKNOWN"])
def test_unconfigured_roles_have_no_public_portal_pages(role):
    assert pages_for_role(role) == ()
