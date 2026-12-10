"""Summaries: the structured intake summary that a doctor reviews, edits and approves.

ai_draft keeps the AI's original version and never changes (a trigger refuses updates, see app/db/ddl.py).
content is the version the doctor edits and approves. Comparing the two shows what the doctor changed.
An approved summary never changes again (a second trigger refuses it). revision counts the saved versions, so
an edit made from an old copy (another window) is refused instead of silently overwriting newer work.
"""

import copy
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Self

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import EncryptedJSON, JSONValue, db_enum

AI_MODEL_MAX_LENGTH = 100


class SummaryStatus(StrEnum):
    """A summary is a draft until a doctor approves it."""

    DRAFT = "draft"
    APPROVED = "approved"


class Summary(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One summary per intake. ai_draft and content are encrypted."""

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
    ai_draft: Mapped[JSONValue] = mapped_column(EncryptedJSON())
    ai_model: Mapped[str] = mapped_column(String(AI_MODEL_MAX_LENGTH))  # which model wrote ai_draft
    content: Mapped[JSONValue] = mapped_column(EncryptedJSON())
    status: Mapped[SummaryStatus] = mapped_column(
        db_enum(SummaryStatus, "summary_status"),
        default=SummaryStatus.DRAFT,
        server_default=SummaryStatus.DRAFT.value,
    )
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    approved_at: Mapped[datetime | None]
    # Raised by SQLAlchemy on every UPDATE, which runs as "... WHERE id = :id AND revision = :old"
    revision: Mapped[int] = mapped_column(server_default="1")

    __mapper_args__ = {"version_id_col": revision}

    @classmethod
    def from_ai_draft(cls, intake_session_id: uuid.UUID, draft: JSONValue, ai_model: str) -> Self:
        """Create a summary whose editable content starts as a separate copy of the AI draft."""
        return cls(
            intake_session_id=intake_session_id,
            ai_draft=draft,
            ai_model=ai_model,
            content=copy.deepcopy(draft),  # a separate copy, so editing content never touches ai_draft
        )
