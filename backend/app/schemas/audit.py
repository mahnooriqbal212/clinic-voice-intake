"""Audit log models: the filters admin can use and the page of entries sent back."""

import uuid
from datetime import datetime
from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.db.models import ActorRole, AuditAction
from app.db.models.audit_log import TARGET_TYPE_MAX_LENGTH

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


class AuditLogQuery(BaseModel):
    """Query parameters for reading the audit log. Every filter is optional; unknown parameters are refused.

    Pages go backwards in time: pass the previous reply's next_before_id as before_id to get older entries.
    """

    model_config = ConfigDict(extra="forbid")

    before_id: int | None = Field(default=None, ge=1)
    limit: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    action: AuditAction | None = None
    user_id: uuid.UUID | None = None
    target_type: str | None = Field(default=None, max_length=TARGET_TYPE_MAX_LENGTH)
    target_id: uuid.UUID | None = None
    since: AwareDatetime | None = None  # entries at or after this moment
    until: AwareDatetime | None = None  # entries before this moment

    @model_validator(mode="after")
    def check_time_range(self) -> Self:
        if self.since is not None and self.until is not None and self.since >= self.until:
            raise ValueError("'since' must be earlier than 'until'.")
        return self


class AuditEntry(BaseModel):
    """One audit entry, with the name and email of the staff member who acted (when there is one)."""

    id: int
    created_at: datetime
    action: AuditAction
    actor_role: ActorRole
    user_id: uuid.UUID | None
    user_email: str | None
    user_full_name: str | None
    target_type: str | None
    target_id: uuid.UUID | None


class AuditPage(BaseModel):
    """Newest entries first. next_before_id is empty when there are no older entries."""

    items: list[AuditEntry]
    next_before_id: int | None
