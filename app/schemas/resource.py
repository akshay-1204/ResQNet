from pydantic import BaseModel, Field, ConfigDict


class ResourceCreate(BaseModel):
    resource_name: str = Field(min_length=2, max_length=100)
    category: str = Field(min_length=2, max_length=50)
    unit: str = Field(min_length=1, max_length=30)
    description: str | None = None


class ResourceUpdate(BaseModel):
    resource_name: str | None = Field(default=None, min_length=2, max_length=100)
    category: str | None = None
    unit: str | None = None
    description: str | None = None


class ResourceResponse(BaseModel):
    id: int
    resource_name: str
    category: str
    unit: str
    description: str | None = None

    model_config = ConfigDict(from_attributes=True)