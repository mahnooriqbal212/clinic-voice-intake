"""Intake sessions: the pre-visit conversation between a patient and the assistant.

The patient reaches a session through a temporary link. Only the SHA-256 hash of the link's token is stored,
never the token itself, so a database leak gives nobody a working link.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CHAR, CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import EncryptedJSON, JSONValue, db_enum

LANGUAGE_CODE_MAX_LENGTH = 16  # short codes such as "en", "ur" or "ur-roman"
TOKEN_HASH_LENGTH = 64  # a SHA-256 hash written as hex


class IntakeStatus(StrEnum):
    """Where an intake stands. Receptionists may see this, and nothing else about the intake."""

    PENDING = "pending"  # link created, patient has not started
    IN_PROGRESS = "in_progress"  # patient gave consent and is answering
    COMPLETED = "completed"  # patient finished answering
    EXPIRED = "expired"  # link ran out before the patient finished


STATUSES_WITHOUT_CONSENT = (IntakeStatus.PENDING, IntakeStatus.EXPIRED)
STATUSES_WITHOUT_CONSENT_SQL = ", ".join(f"'{status.value}'" for status in STATUSES_WITHOUT_CONSENT)


class IntakeSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One intake per appointment. The transcript is encrypted."""

    __tablename__ = "intake_sessions"
    __table_args__ = (
        # The database refuses any started intake without recorded consent
        CheckConstraint(
            f"status IN ({STATUSES_WITHOUT_CONSENT_SQL}) OR consent_given_at IS NOT NULL",
            name="consent_before_start",
        ),
        CheckConstraint(
            f"status != '{IntakeStatus.COMPLETED.value}' OR completed_at IS NOT NULL",
            name="completed_has_time",
        ),
        # Only a lower-case hex SHA-256 hash fits, so a raw token can never be stored by mistake
        CheckConstraint(f"token_hash ~ '^[0-9a-f]{{{TOKEN_HASH_LENGTH}}}$'", name="token_hash_is_sha256_hex"),
    )

    appointment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("appointments.id", ondelete="RESTRICT"), unique=True
    )
    status: Mapped[IntakeStatus] = mapped_column(
        db_enum(IntakeStatus, "intake_status"),
        default=IntakeStatus.PENDING,
        server_default=IntakeStatus.PENDING.value,
    )
    # UNIQUE: each token opens exactly one intake, and the unique index makes the lookup instant
    token_hash: Mapped[str] = mapped_column(CHAR(TOKEN_HASH_LENGTH), unique=True)
    token_expires_at: Mapped[datetime]
    consent_given_at: Mapped[datetime | None]
    language: Mapped[str | None] = mapped_column(String(LANGUAGE_CODE_MAX_LENGTH))
    # List of conversation turns, for example [{"role": "assistant", "text": "..."}, ...]
    transcript: Mapped[JSONValue | None] = mapped_column(EncryptedJSON())
    completed_at: Mapped[datetime | None]
