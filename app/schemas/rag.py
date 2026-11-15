
from typing import Any

from pydantic import BaseModel, Field, ConfigDict


# -----------------------------------------
# RAG SEMANTIC SEARCH SCHEMAS
# -----------------------------------------

class RAGSearchRequest(BaseModel):
    """
    Request schema for semantic document search.
    """

    query: str = Field(
        min_length=1,
        max_length=2000
    )

    top_k: int = Field(
        default=5,
        ge=1,
        le=20
    )

    document_id: int | None = Field(
        default=None,
        ge=1
    )


class RAGSearchResult(BaseModel):
    """
    One retrieved document chunk.
    """

    chunk_id: int
    document_id: int
    document_name: str
    organization_id: int | None = None
    page_number: int | None = None
    chunk_content: str
    chunk_metadata: dict[str, Any] | None = None
    similarity_score: float

    model_config = ConfigDict(
        from_attributes=True
    )


class RAGSearchResponse(BaseModel):
    """
    Response containing retrieved document chunks.
    """

    query: str
    total_results: int
    results: list[RAGSearchResult]


# -----------------------------------------
# RAG QUESTION ANSWERING SCHEMAS
# -----------------------------------------

class RAGAskRequest(BaseModel):
    """
    Request schema for AI question answering.
    """

    question: str = Field(
        min_length=1,
        max_length=2000
    )

    top_k: int = Field(
        default=5,
        ge=1,
        le=20
    )

    document_id: int | None = Field(
        default=None,
        ge=1
    )


class RAGSource(BaseModel):
    """
    Source document information for an AI answer.
    """

    reference: str
    chunk_id: int
    document_id: int
    document_name: str
    page_number: int | None = None
    similarity_score: float


class RAGAskResponse(BaseModel):
    """
    AI-generated answer with document sources.
    """

    question: str
    answer: str
    sources: list[RAGSource]
