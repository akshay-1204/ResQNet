
from pydantic import BaseModel, Field, ConfigDict


class ResourceRecommendation(BaseModel):
    resource_id: int = Field(gt=0)
    resource_name: str
    category: str
    unit: str

    organization_id: int = Field(gt=0)
    inventory_id: int = Field(gt=0)
    offer_id: int | None = Field(default=None, gt=0)

    available_quantity: int = Field(ge=0)
    reserved_quantity: int = Field(ge=0)
    dispatched_quantity: int = Field(default=0, ge=0)
    damaged_quantity: int = Field(default=0, ge=0)

    requested_quantity: int | None = Field(
        default=None,
        gt=0,
    )

    shortage_quantity: int | None = Field(
        default=None,
        ge=0,
    )

    can_fulfill: bool | None = None
    reason: str
    limitations: list[str] = Field(default_factory=list)
    availability_checked_at: str | None = None

    model_config = ConfigDict(extra="forbid")


class ResourceAgentResult(BaseModel):
    request_id: int = Field(gt=0)
    people_count: int = Field(gt=0)

    assistance_required: list[str] = Field(
        default_factory=list
    )

    recommended_resources: list[ResourceRecommendation] = (
        Field(default_factory=list)
    )

    missing_information: list[str] = Field(
        default_factory=list
    )

    insufficient_resources: bool | None = None
    shortages: list[dict] = Field(default_factory=list)
    vehicle_candidates: list[dict] = Field(default_factory=list)
    ngo_candidates: list[dict] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")
