"""Patients. They have no account and reach their intake only through a temporary link."""

import uuid
from datetime import date

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import NAME_MAX_LENGTH, Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import EncryptedDate, EncryptedText


class Patient(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One patient. Phone and date of birth are encrypted; the name stays readable for search."""

    __tablename__ = "patients"

    full_name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH))
    phone: Mapped[str] = mapped_column(EncryptedText())
    date_of_birth: Mapped[date] = mapped_column(EncryptedDate())
    # The staff member who registered the patient. RESTRICT: a user with patients can never be deleted
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
