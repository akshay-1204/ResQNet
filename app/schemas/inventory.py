from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict, model_validator


class InventoryCreate(BaseModel):
    organization_id: int
    resource_id: int
    available_quantity: int = Field(default=0, ge=0)
    reserved_quantity: int = Field(default=0, ge=0)
    storage_location: str = Field(default="Unspecified", min_length=1, max_length=240)
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def cannot_seed_reservations(self):
        if self.reserved_quantity:
            raise ValueError("Reserved stock can only be created by a human-approved allocation")
        return self


class InventoryUpdate(BaseModel):
    available_quantity: int | None = Field(default=None, ge=0)
    reserved_quantity: int | None = Field(default=None, ge=0)
    storage_location: str | None = Field(default=None, min_length=1, max_length=240)
    expires_at: datetime | None = None


class InventoryResponse(BaseModel):
    id: int
    organization_id: int
    resource_id: int
    available_quantity: int
    reserved_quantity: int
    physical_quantity: int = 0
    dispatched_quantity: int = 0
    distributed_quantity: int = 0
    damaged_quantity: int = 0
    storage_location: str = "Unspecified"
    expires_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)
