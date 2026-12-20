
from pydantic import BaseModel, Field, ConfigDict


class VolunteerRecommendation(BaseModel):
    volunteer_id: int = Field(gt=0)
    user_id: int = Field(gt=0)

    organization_id: int | None = None

    skills: list[str] = Field(
        default_factory=list
    )

    matched_skills: list[str] = Field(
        default_factory=list
    )

    availability_status: str
    verification_status: str

    match_score: int = Field(
        ge=0,
        default=0,
    )

    reason: str
    public_reference_id: str | None = None
    available_capacity: int = Field(default=0, ge=0)
    distance_km: float | None = Field(default=None, ge=0)
    location_uncertain: bool = True
    active_assignments: int = Field(default=0, ge=0)
    reasons: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class VolunteerAgentResult(BaseModel):
    request_id: int = Field(gt=0)

    assistance_required: list[str] = Field(
        default_factory=list
    )

    recommended_volunteers: list[
        VolunteerRecommendation
    ] = Field(default_factory=list)

    missing_information: list[str] = Field(
        default_factory=list
    )

    no_suitable_volunteers: bool = False

    model_config = ConfigDict(extra="forbid")
