"""Staff accounts: admin, doctors and receptionists. Patients never have an account."""

from enum import StrEnum

from sqlalchemy import Enum, String, true
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

EMAIL_MAX_LENGTH = 254  # the longest valid email address
NAME_MAX_LENGTH = 120
PASSWORD_HASH_MAX_LENGTH = 255  # an argon2 or bcrypt hash fits easily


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
    role: Mapped[UserRole] = mapped_column(
        # values_callable stores "doctor", not the Python name "DOCTOR"
        Enum(UserRole, name="user_role", values_callable=lambda roles: [role.value for role in roles])
    )
    # A disabled account keeps its history but can no longer log in
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())

    @validates("email")
    def normalize_email(self, _key: str, email: str) -> str:
        """Store emails trimmed and in lower case, so Ali@Clinic.pk and ali@clinic.pk are one account."""
        return email.strip().lower()
