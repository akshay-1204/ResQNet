
from pydantic import BaseModel, Field, ConfigDict
from datetime import datetime


class PolicySource(BaseModel):
    """
    Evidence reference returned by the existing RAG system.
    """

    reference: str = Field(min_length=1)

    chunk_id: int = Field(gt=0)
    document_id: int | None = Field(default=None, gt=0)
    document_name: str = Field(min_length=1)

    page_number: int | None = Field(
        default=None,
        ge=1,
    )

    similarity_score: float = Field(
        ge=-1,
        le=1,
    )
    issuing_authority: str | None = None
    document_version: int | None = None
    version_label: str | None = None
    section_heading: str | None = None
    source_locator: str | None = None
    source_url: str | None = None
    effective_date: datetime | None = None
    excerpt: str | None = None

    model_config = ConfigDict(extra="forbid")


class PolicyAgentResult(BaseModel):
    """
    Structured, advisory Policy Agent response.

    This result never authorizes relief allocations.
    """

    request_id: int = Field(gt=0)
    # When no document is caller-selected, the shared RAG service searches
    # all role-authorized active versions applicable to persisted request context.
    document_id: int | None = Field(default=None, gt=0)

    question: str = Field(
        min_length=1,
        max_length=2000,
    )

    answer: str = Field(min_length=1)

    sources: list[PolicySource] = Field(
        default_factory=list
    )

    evidence_found: bool = False

    missing_information: list[str] = Field(
        default_factory=list
    )

    requires_human_review: bool = True

    model_config = ConfigDict(extra="forbid")
