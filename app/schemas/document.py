from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field, ConfigDict


class DocumentCreate(BaseModel):
    organization_id: int | None = None
    document_name: str = Field(min_length=1, max_length=200)
    document_type: str = Field(min_length=1, max_length=50)
    access_level: str = Field(min_length=1, max_length=30)


class DocumentUpdate(BaseModel):
    document_name: str | None = None
    document_type: str | None = None
    access_level: str | None = None
    organization_id: int | None = None


class DocumentResponse(BaseModel):
    id: int
    organization_id: int | None = None
    document_name: str
    document_type: str
    access_level: str
    document_status: str
    uploaded_by: int
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


# DOCUMENT CHUNK SCHEMAS

class DocumentChunkCreate(BaseModel):
    organization_id: int | None = None
    chunk_content: str = Field(min_length=1)
    page_number: int | None = Field(default=None, ge=1)
    chunk_metadata: dict[str, Any] | None = None


class DocumentChunkResponse(BaseModel):
    id: int
    document_id: int
    organization_id: int | None = None
    chunk_content: str
    page_number: int | None = None
    chunk_metadata: dict[str, Any] | None = None

    model_config = ConfigDict(from_attributes=True)
