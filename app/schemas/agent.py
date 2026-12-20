from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field, ConfigDict


class AgentRunCreate(BaseModel):
    workflow_id: str = Field(min_length=1, max_length=100)
    agent_name: str = Field(min_length=1, max_length=100)
    request_id: int | None = None
    input_data: Any | None = None


class AgentRunResponse(BaseModel):
    id: int
    workflow_id: str
    agent_name: str
    request_id: int | None = None
    execution_status: str
    input_data: Any | None = None
    output_data: Any | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)
