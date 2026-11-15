from typing import Literal

from pydantic import BaseModel, Field, ConfigDict, model_validator


class AllocationResourceRecommendation(BaseModel):
    inventory_id: int = Field(gt=0)
    resource_id: int = Field(gt=0)
    resource_name: str = Field(min_length=1)

    requested_quantity: int = Field(gt=0)
    available_quantity: int = Field(ge=0)

    unit: str = Field(min_length=1)
    reason: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_available_quantity(self):
        if self.requested_quantity > self.available_quantity:
            raise ValueError(
                "Requested quantity exceeds available inventory"
            )
        return self


class AllocationShelterRecommendation(BaseModel):
    shelter_id: int = Field(gt=0)
    shelter_name: str = Field(min_length=1)

    total_capacity: int = Field(gt=0)
    current_occupancy: int = Field(ge=0)
    required_spaces: int = Field(gt=0)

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

    recommendation_summary: str = Field(min_length=1)

    missing_information: list[str] = Field(
        default_factory=list
    )

    requires_human_approval: Literal[True] = True

    allocation_created: Literal[False] = False

    inventory_reserved: Literal[False] = False

    shelter_occupancy_updated: Literal[False] = False
