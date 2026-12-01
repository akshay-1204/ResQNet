from datetime import datetime

from pydantic import BaseModel, ConfigDict


class NotificationResponse(BaseModel):
    """A notification visible to its recipient or authorized staff."""

    id: int
    user_id: int
    request_id: int | None = None
    notification_type: str
    title: str
    message: str
    is_read: bool
    email_status: str
    created_at: datetime | None = None
    sent_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)

