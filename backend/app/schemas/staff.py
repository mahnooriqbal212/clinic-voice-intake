"""Staff account models: the public profile, the admin's view, and account creation."""

import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.db.models import UserRole
from app.db.models.user import EMAIL_MAX_LENGTH, clean_email
from app.schemas.common import PersonName

# Something@something.something with no spaces. Emails are only login names here, never used to send mail
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
INVALID_EMAIL_MESSAGE = "Please enter a valid email address."

# Admin can create these roles only. Admin accounts come from the seed script
ManageableRole = Literal[UserRole.DOCTOR, UserRole.RECEPTIONIST]


def check_staff_email(email: str) -> str:
    """Return the cleaned email (trimmed, lower case), or refuse one that does not look like an address."""
    cleaned = clean_email(email)
    if not EMAIL_PATTERN.fullmatch(cleaned):
        raise ValueError(INVALID_EMAIL_MESSAGE)
    return cleaned


StaffEmail = Annotated[str, Field(min_length=3, max_length=EMAIL_MAX_LENGTH), AfterValidator(check_staff_email)]


class StaffProfile(BaseModel):
    """The safe public view of a staff account (never the password hash)."""

    model_config = ConfigDict(from_attributes=True)  # can be built straight from a User row

    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole
    must_change_password: bool  # the app shows the "choose a new password" screen while this is true


class StaffAccount(StaffProfile):
    """What admin sees about an account."""

    is_active: bool
    created_at: datetime


class NewStaffRequest(BaseModel):
    """What admin sends to create a doctor or receptionist account."""

    email: StaffEmail
    full_name: PersonName
    role: ManageableRole


class TemporaryPasswordReply(BaseModel):
    """A one-time password, shown to admin once and never stored in plain text."""

    temporary_password: str


class CreatedStaffAccount(TemporaryPasswordReply):
    """A new account and its temporary password."""

    account: StaffAccount


class DoctorOption(BaseModel):
    """A doctor reception can book: just enough to show in a list."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str


class StaffListItem(BaseModel):
    """One account in admin's staff list, with its login lock."""

    account: StaffAccount
    locked_seconds: int  # how long the login stays locked; 0 when it is not locked
