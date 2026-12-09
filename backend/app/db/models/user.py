"""Staff accounts: admin, doctors and receptionists. Patients never have an account."""

from enum import StrEnum

from sqlalchemy import String, false, text, true
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import NAME_MAX_LENGTH, Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import db_enum

EMAIL_MAX_LENGTH = 254  # the longest valid email address
PASSWORD_HASH_MAX_LENGTH = 255  # an argon2 or bcrypt hash fits easily


def clean_email(email: str) -> str:
    """Trim spaces and use lower case, so Ali@Clinic.pk and ali@clinic.pk mean the same account."""
    return email.strip().lower()


class UserRole(StrEnum):
    """What a staff member is allowed to do."""

    ADMIN = "admin"
    DOCTOR = "doctor"
    RECEPTIONIST = "receptionist"


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One staff member who can log in."""

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(EMAIL_MAX_LENGTH), unique=True)
    password_hash: Mapped[str] = mapped_column(String(PASSWORD_HASH_MAX_LENGTH))
    full_name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH))
    role: Mapped[UserRole] = mapped_column(db_enum(UserRole, "user_role"))
    # A disabled account keeps its history but can no longer log in
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    # True while the account still uses a temporary password set by admin
    must_change_password: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Every token carries the number current when it was made; raising it (on a password change, reset or
    # disable) makes every older token stop working
    token_version: Mapped[int] = mapped_column(default=0, server_default=text("0"))

    @validates("email")
    def normalize_email(self, _key: str, email: str) -> str:
        """Store every email in its clean form, so one person can only ever have one account."""
        return clean_email(email)
