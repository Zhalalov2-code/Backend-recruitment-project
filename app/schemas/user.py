from pydantic import BaseModel, ConfigDict, EmailStr
from typing import Optional
from datetime import datetime

"""
Единые Pydantic-схемы пользователей (для водителей и менеджеров).
"""

class FirebaseTokenExchange(BaseModel):
    id_token: str
    full_name: Optional[str] = None
    phone: Optional[str] = None


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    role: str

class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    email: str
    phone: Optional[str] = None
    full_name: str
    role: str
    is_active: bool

class UserProfileUpdate(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[EmailStr] = None

class AdminUserUpdate(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[EmailStr] = None
    role: Optional[str] = None
    is_active: Optional[bool] = None
