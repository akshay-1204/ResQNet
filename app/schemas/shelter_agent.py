
from pydantic import BaseModel, Field


class ShelterRecommendation(BaseModel):
    shelter_id: int
    name: str
    address: str

    available_capacity: int = Field(ge=0)
    requested_people: int = Field(gt=0)

    can_accommodate: bool

    facilities: list[str] = Field(default_factory=list)

    distance_km: float | None = Field(
        default=None,
        ge=0,
    )

    reason: str
    organization_id: int | None = None
    total_capacity: int | None = Field(default=None, gt=0)
    current_occupancy: int | None = Field(default=None, ge=0)
    reserved_occupancy: int = Field(default=0, ge=0)
    accessibility: dict = Field(default_factory=dict)
    reasons: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class ShelterAgentResult(BaseModel):
    request_id: int
    people_count: int = Field(gt=0)

    recommended_shelters: list[ShelterRecommendation] = (
        Field(default_factory=list)
    )

    insufficient_capacity: bool = False

    missing_information: list[str] = (
        Field(default_factory=list)
    )
