from typing import Literal

from typing import Any
from typing import Any
from pydantic import BaseModel, Field, ConfigDict, model_validator


class AllocationResourceRecommendation(BaseModel):
    inventory_id: int = Field(gt=0)
    resource_id: int = Field(gt=0)
    resource_name: str = Field(min_length=1)

    requested_quantity: int = Field(gt=0)
    proposed_quantity: int = Field(gt=0)
    available_quantity: int = Field(ge=0)
    shortage_quantity: int = Field(ge=0)
    availability_snapshot: dict[str, Any] = Field(default_factory=dict)

    unit: str = Field(min_length=1)
    reason: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_available_quantity(self):
        if self.proposed_quantity > self.available_quantity:
            raise ValueError("Proposed quantity exceeds available inventory")
        if self.proposed_quantity + self.shortage_quantity != self.requested_quantity:
            raise ValueError("Proposed quantity and shortage must reconcile")
        return self


class AllocationShelterRecommendation(BaseModel):
    shelter_id: int = Field(gt=0)
    shelter_name: str = Field(min_length=1)

    total_capacity: int = Field(gt=0)
    current_occupancy: int = Field(ge=0)
    required_spaces: int = Field(gt=0)
    available_capacity_snapshot: int = Field(ge=0)
    accessibility: dict[str, Any] = Field(default_factory=dict)
    facilities: list[str] = Field(default_factory=list)

    reason: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_shelter_capacity(self):
        if self.current_occupancy > self.total_capacity:
            raise ValueError(
                "Current occupancy exceeds shelter capacity"
            )

        remaining_spaces = (
            self.total_capacity - self.current_occupancy
        )

        if self.required_spaces > remaining_spaces:
            raise ValueError(
                "Shelter does not have enough remaining capacity"
            )

        return self


class AllocationVolunteerRecommendation(BaseModel):
    volunteer_id: int = Field(gt=0)

    verification_status: Literal["VERIFIED"]
    availability_status: Literal["AVAILABLE"]
    public_reference_id: str | None = None
    active_assignments: int = Field(default=0, ge=0)
    available_capacity: int = Field(default=0, ge=0)

    reason: str = Field(min_length=1)


class AllocationAgentResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: int = Field(gt=0)
    people_count: int = Field(gt=0)

    request_status: str

    shelter: AllocationShelterRecommendation | None = None

    volunteer: AllocationVolunteerRecommendation | None = None

    resources: list[AllocationResourceRecommendation] = Field(
        default_factory=list
    )

    workflow_reference: str | None = None
    request_reference: str | None = None
    proposal_version: int | None = Field(default=None, gt=0)
    disaster_reference: str | None = None
    disaster_config_version: int | None = None
    geographic_zone: str | None = None
    deterministic_priority: str | None = None
    requested_assistance: list[dict[str, Any]] = Field(default_factory=list)
    proposed_assistance: list[dict[str, Any]] = Field(default_factory=list)
    unfulfilled_requirements: list[dict[str, Any]] = Field(default_factory=list)
    vehicle_recommendations: list[dict[str, Any]] = Field(default_factory=list)
    ngo_recommendations: list[dict[str, Any]] = Field(default_factory=list)
    policy_citations: list[dict[str, Any]] = Field(default_factory=list)
    availability_snapshots: dict[str, Any] = Field(default_factory=dict)
    matching_reasons: list[str] = Field(default_factory=list)
    relevant_limitations: list[str] = Field(default_factory=list)
    review_status: str = "PENDING_HUMAN_REVIEW"
    partial_fulfillment: bool = False
    fulfillment_status: Literal["FULL", "PARTIAL", "UNAVAILABLE", "NOT_QUANTIFIED"] = "NOT_QUANTIFIED"

    recommendation_summary: str = Field(min_length=1)

    missing_information: list[str] = Field(
        default_factory=list
    )

    requires_human_approval: Literal[True] = True

    allocation_created: Literal[False] = False

    inventory_reserved: Literal[False] = False

    shelter_occupancy_updated: Literal[False] = False
