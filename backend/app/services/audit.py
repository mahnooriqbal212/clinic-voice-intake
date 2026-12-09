"""Writing entries to the append-only audit log, and reading it back for admin.

The writing helpers only add the entry to the session. The caller commits, so the entry is saved together with the
action it describes: if the action is rolled back, its audit entry is rolled back too.
"""

import uuid
from typing import Any

from sqlalchemy import ColumnElement, Row, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ActorRole, AuditAction, AuditLog, User
from app.schemas.audit import AuditEntry, AuditLogQuery, AuditPage

# Filters that keep only entries whose column equals the given value
EQUALITY_FILTERS = {
    "action": AuditLog.action,
    "user_id": AuditLog.user_id,
    "target_type": AuditLog.target_type,
    "target_id": AuditLog.target_id,
}


def actor_role_for(user: User) -> ActorRole:
    """The audit role of a staff member (their account role, written the same way)."""
    return ActorRole(user.role.value)


def record_audit(
    db: AsyncSession,
    action: AuditAction,
    actor_role: ActorRole,
    user_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
) -> AuditLog:
    """Add one audit entry. Never pass medical details: the table has no free-text column on purpose."""
    entry = AuditLog(
        user_id=user_id, actor_role=actor_role, action=action, target_type=target_type, target_id=target_id
    )
    db.add(entry)
    return entry


def record_staff_action(
    db: AsyncSession,
    user: User,
    action: AuditAction,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
) -> AuditLog:
    """Add an audit entry for something a staff member did."""
    return record_audit(db, action, actor_role_for(user), user.id, target_type, target_id)


def audit_conditions(query: AuditLogQuery) -> list[ColumnElement[bool]]:
    """Turn the filters that were given into WHERE conditions."""
    conditions = [
        column == getattr(query, name)
        for name, column in EQUALITY_FILTERS.items()
        if getattr(query, name) is not None
    ]
    if query.before_id is not None:
        conditions.append(AuditLog.id < query.before_id)
    if query.since is not None:
        conditions.append(AuditLog.created_at >= query.since)
    if query.until is not None:
        conditions.append(AuditLog.created_at < query.until)
    return conditions


def to_audit_entry(row: Row[Any]) -> AuditEntry:
    """Build one reply entry from an audit row and the acting user's email and name."""
    entry: AuditLog = row.AuditLog
    return AuditEntry(
        id=entry.id,
        created_at=entry.created_at,
        action=entry.action,
        actor_role=entry.actor_role,
        user_id=entry.user_id,
        user_email=row.email,
        user_full_name=row.full_name,
        target_type=entry.target_type,
        target_id=entry.target_id,
    )


async def read_audit_page(db: AsyncSession, query: AuditLogQuery) -> AuditPage:
    """One page of the audit log, newest first (keyset paging on the id).

    One extra row is fetched only to learn whether older entries exist; it is not returned.
    """
    statement = (
        select(AuditLog, User.email, User.full_name)
        .outerjoin(User, User.id == AuditLog.user_id)
        .where(*audit_conditions(query))
        .order_by(AuditLog.id.desc())
        .limit(query.limit + 1)
    )
    rows = (await db.execute(statement)).all()
    has_older = len(rows) > query.limit
    page = rows[: query.limit]
    return AuditPage(
        items=[to_audit_entry(row) for row in page],
        next_before_id=page[-1].AuditLog.id if has_older else None,
    )
