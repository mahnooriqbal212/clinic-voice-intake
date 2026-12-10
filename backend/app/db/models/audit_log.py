"""Audit log: who did what, and when. Only admin reads it.

Rows are only ever added: a database trigger rejects UPDATE and DELETE on this table.
There is deliberately no free-text column, so medical details can never be written here.
"""

import uuid
from enum import StrEnum

from sqlalchemy import BigInteger, ForeignKey, Identity, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin
from app.db.types import db_enum

TARGET_TYPE_MAX_LENGTH = 50


class ActorRole(StrEnum):
    """Who acted: a staff role, a patient (through their link) or the system itself."""

    ADMIN = "admin"
    DOCTOR = "doctor"
    RECEPTIONIST = "receptionist"
    PATIENT = "patient"
    SYSTEM = "system"


class AuditAction(StrEnum):
    """What happened. Stored as plain text, so a new action needs no migration."""

    LOGIN_SUCCEEDED = "login_succeeded"
    LOGIN_FAILED = "login_failed"
    LOGOUT = "logout"
    ACCOUNT_CREATED = "account_created"
    ACCOUNT_DISABLED = "account_disabled"
    ACCOUNT_ENABLED = "account_enabled"
    ACCOUNT_LOCKED = "account_locked"  # too many failed logins; the email waits before trying again
    ACCOUNT_UNLOCKED = "account_unlocked"  # admin ended a lock early
    PASSWORD_RESET = "password_reset"  # admin gave the account a new temporary password
    PASSWORD_CHANGED = "password_changed"  # a staff member chose their own new password
    INTAKE_LINK_CREATED = "intake_link_created"  # reception made the first link for a visit
    INTAKE_LINK_REPLACED = "intake_link_replaced"  # reception made a new link; the old one stopped working
    CONSENT_GIVEN = "consent_given"
    CONSENT_WITHDRAWN = "consent_withdrawn"
    EMERGENCY_DETECTED = "emergency_detected"  # the emergency check flagged a patient answer
    SAFETY_CHECK_FAILED = "safety_check_failed"  # the emergency check could not run for a patient answer
    INTAKE_COMPLETED = "intake_completed"  # the conversation ended and the doctor's draft summary was made
    RECORD_CREATED = "record_created"
    RECORD_VIEWED = "record_viewed"
    RECORD_EDITED = "record_edited"
    SUMMARY_APPROVED = "summary_approved"


class AuditLog(CreatedAtMixin, Base):
    """One recorded action."""

    __tablename__ = "audit_logs"
    # Admin reads the newest entries first
    __table_args__ = (Index("ix_audit_logs_created_at", "created_at"),)

    # A counting id (never shown in URLs) keeps entries in the order they were written
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # Empty for a failed login with an unknown email, and for patient or system actions
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    actor_role: Mapped[ActorRole] = mapped_column(db_enum(ActorRole, "actor_role"))
    action: Mapped[AuditAction] = mapped_column(db_enum(AuditAction, "audit_action", native=False))
    # What the action was about, for example target_type="summary" and that summary's id
    target_type: Mapped[str | None] = mapped_column(String(TARGET_TYPE_MAX_LENGTH))
    target_id: Mapped[uuid.UUID | None]
