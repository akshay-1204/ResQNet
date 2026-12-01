from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field, ConfigDict, model_validator


class ApprovalRequestCreate(BaseModel):
    workflow_id: str = Field(min_length=1, max_length=100)
    request_id: int
    approval_type: str = Field(min_length=2, max_length=50)
    proposed_plan: Any

    @model_validator(mode="after")
    def validate_allocation_plan(self):
        if self.approval_type != "ALLOCATION":
            return self

        plan = self.proposed_plan

        if not isinstance(plan, dict):
            raise ValueError(
                "Allocation proposed_plan must be a JSON object"
            )

        required_fields = {
            "shelter_id",
            "volunteer_id",
            "allocation_details",
        }

        if set(plan.keys()) != required_fields:
            raise ValueError(
                "Allocation plan must contain exactly "
                "shelter_id, volunteer_id, and allocation_details"
            )

        for field in ("shelter_id", "volunteer_id"):
            value = plan[field]

            if value is not None and (
                type(value) is not int or value <= 0
            ):
                raise ValueError(
                    f"{field} must be a positive integer or null"
                )

        details = plan["allocation_details"]

        if not isinstance(details, dict) or not details:
            raise ValueError(
                "allocation_details must be a nonempty JSON object"
            )

        if not all(
            isinstance(key, str) for key in details
        ):
            raise ValueError(
                "allocation_details keys must be strings"
            )

        # Resource quantities require explicit inventory references.
        for key, value in details.items():
            if key == "vehicle_id":
                if type(value) is not int or value <= 0:
                    raise ValueError("vehicle_id must be a positive integer")
            elif key != "inventory_reservations" and not isinstance(value, str):
                raise ValueError(
                    "Non-inventory allocation details must be text; "
                    "resource quantities require inventory_reservations"
                )

        # Validate explicitly requested inventory reservations.
        reservations = details.get("inventory_reservations")

        if reservations is not None:
            if not isinstance(reservations, list) or not reservations:
                raise ValueError(
                    "inventory_reservations must be a nonempty list"
                )

            seen_inventory_ids = set()

            for item in reservations:
                if not isinstance(item, dict):
                    raise ValueError(
                        "Each inventory reservation must be an object"
                    )

                if set(item.keys()) != {
                    "inventory_id",
                    "quantity",
                }:
                    raise ValueError(
                        "Each reservation must contain exactly "
                        "inventory_id and quantity"
                    )

                inventory_id = item["inventory_id"]
                quantity = item["quantity"]

                if type(inventory_id) is not int or inventory_id <= 0:
                    raise ValueError(
                        "inventory_id must be a positive integer"
                    )

                if type(quantity) is not int or quantity <= 0:
                    raise ValueError(
                        "quantity must be a positive integer"
                    )

                if inventory_id in seen_inventory_ids:
                    raise ValueError(
                        "Duplicate inventory_id in reservation plan"
                    )

                seen_inventory_ids.add(inventory_id)
        return self

class ApprovalDecisionUpdate(BaseModel):
    decision: str = Field(pattern="^(APPROVED|REJECTED)$")
    remarks: str | None = None


class ApprovalRequestResponse(BaseModel):
    id: int
    workflow_id: str
    request_id: int
    approval_type: str
    proposed_plan: Any
    approved_by: int | None = None
    decision: str
    remarks: str | None = None
    created_at: datetime | None = None
    decided_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)
