
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal


Priority = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]


class IntakeResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    location: str | None = None

    people_count: int | None = Field(
        default=None,
        gt=0
    )

    assistance_required: list[str] = Field(
        default_factory=list
    )

    priority: Priority = "MEDIUM"

    missing_information: list[str] = Field(
        default_factory=list
    )
