import pytest
from frontend.components.portal_access import pages_for_role
@pytest.mark.parametrize(('role', 'required', 'forbidden'), [
    ('CITIZEN', 'My Requests', 'Administration'),
    ('VOLUNTEER', 'Volunteer Profile', 'Administration'),
    ('ORGANIZATION', 'Home', 'Administration'),
    ('SHELTER_MANAGER', 'Shelters', 'Administration'),
    ('RELIEF_COORDINATOR', 'Approvals', 'Administration'),
    ('ADMIN', 'Administration', 'Volunteer Profile'),
])
def test_navigation_matches_role(monkeypatch, role, required, forbidden):
    # The authenticated app owns role navigation through its sidebar radio;
    # the shared top header intentionally contains only identity and sign-out.
    labels = pages_for_role(role)
    assert required in labels
    assert forbidden not in labels
