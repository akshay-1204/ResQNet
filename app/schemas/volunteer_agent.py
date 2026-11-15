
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
