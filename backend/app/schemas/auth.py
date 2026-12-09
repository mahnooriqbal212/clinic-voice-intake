"""Login and password models."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.db.models.user import EMAIL_MAX_LENGTH
from app.schemas.staff import StaffProfile
from app.security.passwords import MIN_PASSWORD_LENGTH, PASSWORD_MAX_LENGTH


class LoginRequest(BaseModel):
    """What the login form sends. Length limits stop oversized input before any work is done."""

    email: str = Field(min_length=3, max_length=EMAIL_MAX_LENGTH)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class TokenResponse(BaseModel):
    """A new token, when it expires, and who it belongs to."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime  # the client renews shortly before this moment
    user: StaffProfile


class ChangePasswordRequest(BaseModel):
    """A staff member replacing their own password. The new one must be at least MIN_PASSWORD_LENGTH long."""

    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    new_password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=PASSWORD_MAX_LENGTH)
