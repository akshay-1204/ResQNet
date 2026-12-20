from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from app.models.models import Vehicle
from test_relief_status_protection import status_context


def test_vehicle_availability_is_revalidated_after_linked_approval(status_context):
    db = status_context["db"]
    vehicle = Vehicle(
        vehicle_type="Van",
        seating_capacity=6,
        availability_status="AVAILABLE",
        operational_status="OPERATIONAL",
        verification_status="VERIFIED",
    )
    db.add(vehicle)
    db.flush()
    from test_relief_status_protection import _prepare_approved_allocation
    payload = _prepare_approved_allocation(status_context, vehicle_id=vehicle.id)
    with TestClient(app) as client:
        vehicle.availability_status = "UNAVAILABLE"
        db.flush()
        assert client.post("/allocations/", json=payload).status_code == 409
        vehicle.availability_status = "AVAILABLE"
        db.flush()
        allocation = client.post("/allocations/", json=payload)
        assert allocation.status_code == 201, allocation.text
        db.refresh(vehicle)
        assert vehicle.availability_status == "AVAILABLE"
        assert client.patch(f"/vehicles/{vehicle.id}/availability", json={"availability_status": "AVAILABLE"}).status_code == 409
        assert client.put(f"/vehicles/{vehicle.id}", json={"availability_status": "AVAILABLE"}).status_code == 409
        cancel = client.patch(f"/allocations/{allocation.json()['id']}/status", json={"status": "CANCELLED"})
        assert cancel.status_code == 200, cancel.text
        db.refresh(vehicle)
        assert vehicle.availability_status == "AVAILABLE"


def test_invalid_vehicle_reference_is_rejected(status_context):
    with TestClient(app) as client:
        response = client.post("/approvals/", json={
            "workflow_id": f"vehicle-test-{uuid4().hex}", "request_id": status_context["request_id"],
            "approval_type": "ALLOCATION", "proposed_plan": {
                "shelter_id": None, "volunteer_id": None,
                "allocation_details": {"vehicle_id": True},
            },
        })
    assert response.status_code == 422
