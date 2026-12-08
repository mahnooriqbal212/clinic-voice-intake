"""Writing entries to the append-only audit log.

These helpers only add the entry to the session. The caller commits, so the entry is saved together with the
action it describes: if the action is rolled back, its audit entry is rolled back too.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ActorRole, AuditAction, AuditLog, User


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
