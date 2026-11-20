from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class MessageCreate(BaseModel):
    body: Optional[str] = None
    file_base64: Optional[str] = None
    file_name: Optional[str] = None
    issue_permit: bool = False


class MessageUpdate(BaseModel):
    body: str


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    application_id: int
    sender_id: int
    sender_name: Optional[str] = None
    sender_role: Optional[str] = None
    body: Optional[str] = None
    attachment_path: Optional[str] = None
    attachment_name: Optional[str] = None
    attachment_mime: Optional[str] = None
    attachment_size: Optional[int] = None
    is_permit: bool = False
    created_at: datetime
    updated_at: Optional[datetime] = None
    deleted_at: Optional[datetime] = None


class MessagePage(BaseModel):
    items: List[MessageResponse]
    has_more: bool = False
    next_before_id: Optional[int] = None
    # Counterpart's read cursor — for WhatsApp-style ticks on own messages
    peer_last_read_message_id: Optional[int] = None


class ChatThreadResponse(BaseModel):
    application_id: int
    tracking_number: Optional[str] = None
    full_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    status: Optional[str] = None
    unread_count: int = 0
    last_message_id: Optional[int] = None
    last_message_body: Optional[str] = None
    last_message_at: Optional[datetime] = None
    last_sender_id: Optional[int] = None
    last_sender_role: Optional[str] = None


class UnreadSummary(BaseModel):
    total_unread: int = 0
    threads: List[ChatThreadResponse] = Field(default_factory=list)


class MarkReadRequest(BaseModel):
    message_id: Optional[int] = None


class ChatContact(BaseModel):
    user_id: int
    full_name: str
    email: str
    phone: Optional[str] = None
    role: str
    application_id: Optional[int] = None
    tracking_number: Optional[str] = None
    application_status: Optional[str] = None
    has_active_chat: bool = False


class CreateChatThreadRequest(BaseModel):
    user_id: int
    application_id: Optional[int] = None
