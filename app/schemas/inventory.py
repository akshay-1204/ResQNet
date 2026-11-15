from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict, model_validator


class InventoryCreate(BaseModel):
    organization_id: int
    resource_id: int
    available_quantity: int = Field(default=0, ge=0)
    reserved_quantity: int = Field(default=0, ge=0)


class InventoryUpdate(BaseModel):
    available_quantity: int | None = Field(default=None, ge=0)
    reserved_quantity: int | None = Field(default=None, ge=0)


class InventoryResponse(BaseModel):
    id: int
    organization_id: int
    resource_id: int
    available_quantity: int
    reserved_quantity: int
    updated_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)