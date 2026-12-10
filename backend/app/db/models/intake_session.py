"""Intake sessions: the pre-visit conversation between a patient and the assistant.

The patient reaches a session through a temporary link. Only the SHA-256 hash of the link's token is stored,
never the token itself, so a database leak gives nobody a working link.
"""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import CHAR, CheckConstraint, ColumnElement, ForeignKey, String, and_, case, func, literal
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import EncryptedJSON, JSONValue, db_enum

LANGUAGE_CODE_MAX_LENGTH = 16  # short codes such as "en", "ur" or "ur-roman"
TOKEN_HASH_LENGTH = 64  # a SHA-256 hash written as hex
CONSENT_VERSION_MAX_LENGTH = 32  # which consent wording the patient accepted, for example "v1"


class IntakeStatus(StrEnum):
    """Where an intake stands. Receptionists may see this, and nothing else about the intake."""

    PENDING = "pending"  # link created, patient has not started
    IN_PROGRESS = "in_progress"  # patient gave consent and is answering
    COMPLETED = "completed"  # patient finished answering
    EXPIRED = "expired"  # link ran out before the patient finished
    WITHDRAWN = "withdrawn"  # patient took back their consent; their answers were removed


class IntakeLanguage(StrEnum):
    """Languages a patient can choose for their intake."""

    ENGLISH = "en"
    URDU = "ur"
    ROMAN_URDU = "ur-roman"  # Urdu written in Latin letters


def sql_list(values: Iterable[StrEnum]) -> str:
    """Enum values as a SQL list for a CHECK constraint, for example 'pending', 'expired'."""
    return ", ".join(f"'{value.value}'" for value in values)


# The statuses in which the patient's link still works (until its expiry time)
OPEN_STATUSES = (IntakeStatus.PENDING, IntakeStatus.IN_PROGRESS)
STATUSES_WITHOUT_CONSENT = (IntakeStatus.PENDING, IntakeStatus.EXPIRED)
STATUSES_WITHOUT_CONSENT_SQL = sql_list(STATUSES_WITHOUT_CONSENT)


class IntakeSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One intake per appointment. The transcript is encrypted.

    "expired" is worked out from token_expires_at when read (see effective_status), never written by a job.
    """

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
        # Consent time and consent wording version are always saved together, or both left empty
        CheckConstraint(
            "(consent_given_at IS NULL) = (consent_version IS NULL)", name="consent_version_with_consent"
        ),
        CheckConstraint(
            f"language IS NULL OR language IN ({sql_list(IntakeLanguage)})", name="language_is_supported"
        ),
        # A withdrawn intake keeps nothing the patient said: the database refuses one that still holds answers
        CheckConstraint(
            f"status != '{IntakeStatus.WITHDRAWN.value}' OR (transcript IS NULL AND agent_state IS NULL)",
            name="withdrawn_has_no_answers",
        ),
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
    consent_version: Mapped[str | None] = mapped_column(String(CONSENT_VERSION_MAX_LENGTH))
    language: Mapped[str | None] = mapped_column(String(LANGUAGE_CODE_MAX_LENGTH))
    # List of conversation turns, for example [{"role": "assistant", "text": "..."}, ...]
    transcript: Mapped[JSONValue | None] = mapped_column(EncryptedJSON())
    # What the assistant has gathered so far: structured answers, search topic and question counts
    agent_state: Mapped[JSONValue | None] = mapped_column(EncryptedJSON())
    # When a possible emergency was first detected in a patient answer (a time only, no medical text)
    emergency_detected_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]

    @hybrid_property
    def effective_status(self) -> IntakeStatus:
        """The status as people should see it: an open intake whose link time has passed shows as expired."""
        if self.status in OPEN_STATUSES and self.token_expires_at <= datetime.now(UTC):
            return IntakeStatus.EXPIRED
        return self.status

    @effective_status.inplace.expression
    @classmethod
    def _effective_status_expression(cls) -> ColumnElement[IntakeStatus]:
        """The same rule in SQL:
        CASE WHEN status IN ('pending', 'in_progress') AND token_expires_at <= now() THEN 'expired' ELSE status END
        """
        link_ran_out = and_(cls.status.in_(OPEN_STATUSES), cls.token_expires_at <= func.now())
        return case((link_ran_out, literal(IntakeStatus.EXPIRED, cls.status.type)), else_=cls.status)
