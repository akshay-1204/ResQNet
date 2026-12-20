from typing import Literal

from pydantic import (
    BaseModel,
    Field,
    ConfigDict,
    model_validator,
)

from app.schemas.location import LocationResult
from app.schemas.shelter_agent import ShelterAgentResult
from app.schemas.resource_agent import ResourceAgentResult
from app.schemas.volunteer_agent import VolunteerAgentResult
from app.schemas.allocation_agent import AllocationAgentResult
from app.schemas.policy_agent import PolicyAgentResult


class SupervisorAgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: int = Field(gt=0)

    requested_quantities: dict[int, int] = Field(
        default_factory=dict
    )

    policy_document_id: int | None = Field(
        default=None,
        gt=0,
    )

    policy_question: str | None = Field(
        default=None,
        min_length=1,
        max_length=2000,
    )

    @model_validator(mode="after")
    def validate_inputs(self):
        for inventory_id, quantity in self.requested_quantities.items():
            if (
                type(inventory_id) is not int
                or inventory_id <= 0
                or type(quantity) is not int
                or quantity <= 0
            ):
                raise ValueError(
                    "Inventory IDs and quantities must "
                    "be positive integers"
                )

        has_document = self.policy_document_id is not None
        has_question = self.policy_question is not None

        if has_document != has_question:
            raise ValueError(
                "Policy document ID and question "
                "must be provided together"
            )

        if has_question:
            self.policy_question = self.policy_question.strip()

            if not self.policy_question:
                raise ValueError(
                    "Policy question cannot be empty"
                )

        return self


class SupervisorProposalInput(SupervisorAgentInput):
    reviewer_id: int | None = Field(default=None, gt=0)
    review_timeout_hours: int = Field(default=24, ge=1, le=168)
    vehicle_id: int | None = Field(default=None, gt=0)
    vehicle_cargo_weight_kg: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    review_timeout_hours: int = Field(default=24, ge=1, le=168)


class SupervisorAgentResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: int = Field(gt=0)
    request_status: str = Field(min_length=1)

    location: LocationResult
    shelter: ShelterAgentResult
    resource: ResourceAgentResult
    volunteer: VolunteerAgentResult
    allocation: AllocationAgentResult

    policy: PolicyAgentResult | None = None

    fraud_review_status: str | None = None
    fraud_risk_score: float | None = Field(default=None, ge=0, le=1)
    fraud_reason_codes: list[str] = Field(default_factory=list)
    executed_agents: list[str] = Field(default_factory=list)
    skipped_agents: dict[str, str] = Field(default_factory=dict)
    disaster_reference: str | None = None
    disaster_config_version: int | None = None
    policy_evidence_status: str = "NOT_CHECKED"

    missing_information: list[str] = Field(
        default_factory=list
    )

    recommendation_summary: str = Field(
        min_length=1
    )

    requires_human_approval: Literal[True] = True

    allocation_created: Literal[False] = False
    inventory_reserved: Literal[False] = False
    notification_sent: Literal[False] = False

    @model_validator(mode="after")
    def validate_request_consistency(self):
        expected_id = self.request_id

        results = (
            self.shelter,
            self.resource,
            self.volunteer,
            self.allocation,
        )

        for result in results:
            if result.request_id != expected_id:
                raise ValueError(
                    "Agent results refer to different "
                    "relief requests"
                )

        if (
            self.policy is not None
            and self.policy.request_id != expected_id
        ):
            raise ValueError(
                "Policy result refers to a different "
                "relief request"
            )

        if self.allocation.request_status != self.request_status:
            raise ValueError(
                "Allocation and Supervisor request "
                "statuses do not match"
            )

        return self
