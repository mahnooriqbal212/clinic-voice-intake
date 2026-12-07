"""Summaries: the structured intake summary that a doctor reviews, edits and approves."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import EncryptedJSON, JSONValue, db_enum


class SummaryStatus(StrEnum):
    """A summary is a draft until a doctor approves it."""

    DRAFT = "draft"
    APPROVED = "approved"


class Summary(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One summary per intake. The content is encrypted."""

    __tablename__ = "summaries"
    __table_args__ = (
        # The database refuses an approval that does not say which doctor approved it and when
        CheckConstraint(
            f"status = '{SummaryStatus.DRAFT.value}' "
            "OR (approved_by_id IS NOT NULL AND approved_at IS NOT NULL)",
            name="approval_has_doctor_and_time",
        ),
    )

    intake_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("intake_sessions.id", ondelete="RESTRICT"), unique=True
    )
    # Structured fields, for example {"chief_complaint": "...", "duration": "...", "medicines": [...]}
    content: Mapped[JSONValue] = mapped_column(EncryptedJSON())
    status: Mapped[SummaryStatus] = mapped_column(
        db_enum(SummaryStatus, "summary_status"),
        default=SummaryStatus.DRAFT,
        server_default=SummaryStatus.DRAFT.value,
    )
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    approved_at: Mapped[datetime | None]
