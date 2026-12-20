from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from test_relief_status_protection import status_context


def test_admin_management_workflows(status_context):
    db = status_context["db"]
    status_context["coordinator"].role = "ADMIN"
    db.flush()
    suffix = uuid4().hex[:8]
    with TestClient(app) as client:
        organization = client.post("/organizations/", json={"name": f"MVP Org {suffix}", "address": "Test address",
                                    "contact_email": f"mvp-{suffix}@example.com", "contact_phone": "9000001234"})
        assert organization.status_code == 201, organization.text
        org_id = organization.json()["id"]
        review = client.patch(
            f"/organizations/{org_id}/verification",
            json={"verification_status": "UNDER_REVIEW", "remarks": "Synthetic review started"},
        )
        assert review.status_code == 200, review.text
        approval = client.patch(
            f"/organizations/{org_id}/verification",
            json={"verification_status": "VERIFIED", "remarks": "Synthetic pending organization test"},
        )
        assert approval.status_code == 409, approval.text
        assert "representative identity" in approval.text.lower()
        vehicle = client.post("/vehicles/", json={"vehicle_type": "Van", "seating_capacity": 5, "organization_id": org_id})
        assert vehicle.status_code == 201, vehicle.text
        assert client.patch(f"/vehicles/{vehicle.json()['id']}/availability", json={"availability_status": "UNAVAILABLE"}).status_code == 200
        resource = client.post("/resources/", json={"resource_name": f"Water {suffix}", "category": "WATER", "unit": "liters"})
        assert resource.status_code == 201, resource.text
        inventory = client.post("/inventory/", json={"organization_id": org_id, "resource_id": resource.json()["id"], "available_quantity": 10, "reserved_quantity": 0})
        assert inventory.status_code == 201, inventory.text
        blocked_inventory_update = client.put(
            f"/inventory/{inventory.json()['id']}",
            json={"available_quantity": 12},
        )
        assert blocked_inventory_update.status_code == 409
        from app.models.models import Inventory
        db.expire_all()
        assert db.get(Inventory, inventory.json()["id"]).available_quantity == 10
        disaster = client.post("/disasters/", json={"event_name": "MVP flood", "disaster_type": "FLOOD", "affected_location": "Test location", "severity": "HIGH", "started_at": datetime.now(timezone.utc).isoformat()})
        assert disaster.status_code == 201, disaster.text
        # V2 requires activation with a versioned zone configuration and an
        # active affected area before a disaster can enter RESPONSE. This
        # test intentionally creates none of those prerequisites.
        transition = client.patch(
            f"/disasters/{disaster.json()['id']}/status",
            json={"status": "CONTAINED"},
        )
        assert transition.status_code == 409, transition.text
        assert client.get(f"/disasters/{disaster.json()['id']}").json()["status"] == "DRAFT"
        assert client.get("/audit-logs/").status_code == 200
