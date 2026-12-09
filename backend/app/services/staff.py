"""Staff account management by admin. Only doctor and receptionist accounts are managed here."""

from typing import NamedTuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditAction, User, UserRole
from app.security.passwords import hash_password, new_temporary_password
from app.services.audit import record_staff_action


class NewStaffAccount(NamedTuple):
    """A newly created account and the temporary password to hand over once."""

    user: User
    temporary_password: str


async def create_staff_account(
    db: AsyncSession, admin: User, email: str, full_name: str, role: UserRole
) -> NewStaffAccount:
    """Add an account with a temporary password that must be changed at first login, and audit it.

    An email already in use is refused by the database's UNIQUE rule, which the API turns into a 409.
    The caller commits.
    """
    temporary_password = new_temporary_password()
    user = User(
        email=email,
        full_name=full_name,
        role=role,
        password_hash=hash_password(temporary_password),
        must_change_password=True,
    )
    db.add(user)
    await db.flush()  # gives the row its id and created_at before the audit entry points to it
    record_staff_action(db, admin, AuditAction.ACCOUNT_CREATED, target_type="user", target_id=user.id)
    return NewStaffAccount(user, temporary_password)
