from contextlib import nullcontext
from pathlib import Path
import sys
import pytest
FRONTEND = Path(__file__).resolve().parents[1] / 'frontend'
if str(FRONTEND) not in sys.path:
    sys.path.append(str(FRONTEND))
from components import top_navigation
@pytest.mark.parametrize(('role', 'required', 'forbidden'), [
    ('CITIZEN', 'My Requests', 'Administration'),
    ('VOLUNTEER', 'Volunteer Profile', 'Administration'),
    ('ORGANIZATION', 'Home', 'Administration'),
    ('SHELTER_MANAGER', 'Shelters', 'Administration'),
    ('RELIEF_COORDINATOR', 'Approvals', 'Administration'),
    ('ADMIN', 'Administration', 'Volunteer Profile'),
])
def test_navigation_matches_role(monkeypatch, role, required, forbidden):
    st = top_navigation.st
    monkeypatch.setattr(st, 'session_state', {'token': 'test', 'user': {'role': role}})
    monkeypatch.setattr(st, 'markdown', lambda *a, **k: None)
    monkeypatch.setattr(st, 'columns', lambda count: [nullcontext() for _ in range(count)])
    monkeypatch.setattr(st, 'popover', lambda *a, **k: nullcontext())
    monkeypatch.setattr(st, 'divider', lambda: None)
    labels = []
    monkeypatch.setattr(st, 'page_link', lambda path, label, **kwargs: labels.append(label))
    top_navigation.render_top_navigation()
    assert required in labels
    assert forbidden not in labels
    if role == 'ADMIN':
        assert labels.index('Administration') < 5
