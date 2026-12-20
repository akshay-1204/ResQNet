from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

PublicRole = Literal["CITIZEN", "VOLUNTEER", "NGO", "ADMIN", "RELIEF_COORDINATOR"]
ScopeLevel = Literal["GLOBAL", "NATIONAL", "STATE", "DISTRICT", "LOCAL"]


class KnowledgeMetadata(BaseModel):
    document_name: str = Field(min_length=1, max_length=200)
    document_type: str = Field(default="POLICY", min_length=1, max_length=50)
    access_level: str = Field(default="PUBLIC_POLICY", min_length=1, max_length=30)
    issuing_authority: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    source_url: HttpUrl | None = None
    publication_date: datetime | None = None
    effective_date: datetime | None = None
    expiry_date: datetime | None = None
    version_label: str = Field(default="1", min_length=1, max_length=80)
    language: str = Field(default="en", min_length=2, max_length=12)
    category: str = Field(min_length=1, max_length=80)
    disaster_types: list[str] = Field(default_factory=list, max_length=30)
    scope_level: ScopeLevel = "NATIONAL"
    state: str | None = Field(default=None, max_length=120)
    district: str | None = Field(default=None, max_length=120)
    locality: str | None = Field(default=None, max_length=160)
    authorized_roles: list[PublicRole] = Field(
        default_factory=lambda: ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN", "RELIEF_COORDINATOR"],
        min_length=1,
    )

    @field_validator("source_url", mode="before")
    @classmethod
    def blank_source_is_absent(cls, value):
        # Internal ResQNet draft policies may have no official external URL.
        # Treat a blank form field as missing rather than fabricating a source.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("source_url")
    @classmethod
    def require_https_source(cls, value):
        if value is not None and value.scheme != "https":
            raise ValueError("Policy source URL must use HTTPS")
        return value

    @field_validator("disaster_types", "authorized_roles")
    @classmethod
    def normalize_lists(cls, value):
        return list(dict.fromkeys(item.strip().upper() for item in value if item.strip()))

    @model_validator(mode="after")
    def validate_applicability(self):
        if self.expiry_date and self.effective_date and self.expiry_date <= self.effective_date:
            raise ValueError("Expiry date must be later than the effective date")
        if self.scope_level in {"STATE", "DISTRICT", "LOCAL"} and not self.state:
            raise ValueError("State applicability requires a state")
        if self.scope_level in {"DISTRICT", "LOCAL"} and not self.district:
            raise ValueError("District applicability requires a district")
        if self.scope_level == "LOCAL" and not self.locality:
            raise ValueError("Local applicability requires a locality")
        if not self.authorized_roles:
            raise ValueError("At least one authorized role is required")
        return self

    def applicability_json(self) -> dict:
        return self.model_dump(
            include={"category", "disaster_types", "scope_level", "state", "district", "locality"},
            mode="json",
        )


class DocumentMetadataUpdate(BaseModel):
    issuing_authority: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    source_url: HttpUrl | None = None
    publication_date: datetime | None = None
    effective_date: datetime | None = None
    expiry_date: datetime | None = None
    category: str | None = Field(default=None, max_length=80)
    disaster_types: list[str] | None = None
    scope_level: ScopeLevel | None = None
    state: str | None = Field(default=None, max_length=120)
    district: str | None = Field(default=None, max_length=120)
    locality: str | None = Field(default=None, max_length=160)
    authorized_roles: list[PublicRole] | None = None

    model_config = ConfigDict(extra="forbid")


class EmbeddingProviderUpdate(BaseModel):
    provider: Literal["NVIDIA", "GEMINI"]
    model: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._/-]+$")
    dimensions: Literal[2048] = 2048

    model_config = ConfigDict(extra="forbid")


class RetrievalContext(BaseModel):
    disaster_id: int | None = Field(default=None, gt=0)
    relief_request_id: int | None = Field(default=None, gt=0)
    assistance_category: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=120)
    district: str | None = Field(default=None, max_length=120)
    locality: str | None = Field(default=None, max_length=160)
