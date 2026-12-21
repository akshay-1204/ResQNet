from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field, ConfigDict
from app.schemas.knowledge import RetrievalContext


class RAGSearchRequest(RetrievalContext):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    document_id: int | None = Field(default=None, ge=1)
    include_inactive: bool = False
    model_config = ConfigDict(extra="forbid")


class RAGSearchResult(BaseModel):
    chunk_id: int
    document_id: int
    document_name: str
    issuing_authority: str | None = None
    document_version: int
    version_label: str | None = None
    page_number: int | None = None
    section_heading: str | None = None
    source_locator: str | None = None
    source_url: str | None = None
    effective_date: datetime | None = None
    excerpt: str
    chunk_content: str
    language: str
    applicability: dict[str, Any] | None = None
    similarity_score: float = Field(ge=0, le=1)
    semantic_similarity: float = Field(ge=-1, le=1)
    keyword_score: float = Field(default=0, ge=0, le=1)


class RAGSearchResponse(BaseModel):
    query: str
    total_results: int
    results: list[RAGSearchResult]
    evidence_found: bool
    insufficient_knowledge: bool
    requires_human_review: bool


class RAGAskRequest(RetrievalContext):
    question: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    document_id: int | None = Field(default=None, ge=1)
    include_inactive: bool = False
    model_config = ConfigDict(extra="forbid")


class RAGSource(BaseModel):
    reference: str
    chunk_id: int
    document_id: int
    document_name: str
    issuing_authority: str | None = None
    document_version: int
    version_label: str | None = None
    page_number: int | None = None
    section_heading: str | None = None
    source_locator: str | None = None
    source_url: str | None = None
    effective_date: datetime | None = None
    excerpt: str
    similarity_score: float = Field(ge=0, le=1)
    semantic_similarity: float | None = Field(default=None, ge=-1, le=1)
    keyword_score: float = Field(default=0, ge=0, le=1)


class RAGAskResponse(BaseModel):
    question: str
    answer: str
    sources: list[RAGSource]
    evidence_found: bool
    insufficient_knowledge: bool
    requires_human_review: bool
    safe_error: str | None = None
