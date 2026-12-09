"""Staff account management by admin. Only doctor and receptionist accounts are managed here.

Admin accounts are invisible to these functions: asking for one gives the same 404 as an unknown id.
"""

import uuid
from typing import NamedTuple, get_args

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditAction, User, UserRole
from app.errors import NotFoundError
from app.schemas.staff import ManageableRole
from app.security.passwords import hash_password, new_temporary_password
from app.services.audit import record_staff_action
from app.services.auth import replace_password, revoke_existing_tokens
from app.services.login_guard import clear_lock, lock_seconds_left

MANAGEABLE_ROLES = frozenset(get_args(ManageableRole))
STAFF_NOT_FOUND_MESSAGE = "We could not find that staff account."
# The audit action written when an account is switched on (True) or off (False)
ACTIVE_CHANGE_ACTIONS = {True: AuditAction.ACCOUNT_ENABLED, False: AuditAction.ACCOUNT_DISABLED}


class NewStaffAccount(NamedTuple):
    """A newly created account and the temporary password to hand over once."""

    user: User
    temporary_password: str


class StaffWithLock(NamedTuple):
    """An account and how many seconds its login stays locked (0 when not locked)."""

    user: User
    locked_seconds: int


def audit_account_action(db: AsyncSession, admin: User, action: AuditAction, account: User) -> None:
    """Audit something admin did to an account."""
    record_staff_action(db, admin, action, target_type="user", target_id=account.id)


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
    audit_account_action(db, admin, AuditAction.ACCOUNT_CREATED, user)
    return NewStaffAccount(user, temporary_password)


async def get_managed_account(db: AsyncSession, account_id: uuid.UUID) -> User:
    """Load a doctor or receptionist account. An unknown id and an admin account both give 404."""
    user = await db.get(User, account_id)
    if user is None or user.role not in MANAGEABLE_ROLES:
        raise NotFoundError(STAFF_NOT_FOUND_MESSAGE)
    return user


async def list_staff_accounts(db: AsyncSession, redis: Redis) -> list[StaffWithLock]:
    """Every doctor and receptionist account, by role and then name, with its login-lock time."""
    users = list(
        await db.scalars(
            select(User)
            .where(User.role.in_(MANAGEABLE_ROLES))
            .order_by(User.role, User.full_name, User.id)
        )
    )
    locks = await lock_seconds_left(redis, [user.email for user in users])
    return [StaffWithLock(user, seconds) for user, seconds in zip(users, locks, strict=True)]


def set_account_active(db: AsyncSession, admin: User, account: User, active: bool) -> None:
    """Switch an account on or off and audit it. Asking for the state it already has changes nothing.

    Either way every earlier token stops working, so a re-enabled person logs in again. The caller commits.
    """
    if account.is_active == active:
        return
    account.is_active = active
    revoke_existing_tokens(account)
    audit_account_action(db, admin, ACTIVE_CHANGE_ACTIONS[active], account)


async def reset_staff_password(db: AsyncSession, redis: Redis, admin: User, account: User) -> str:
    """Give the account a new temporary password and return it. The caller commits.

    Ends every earlier token and any login lock, and the person must choose their own password at next login.
    Redis is cleared first, so if Redis is down nothing changes and the reply is a 503.
    """
    await clear_lock(redis, account.email)
    temporary_password = new_temporary_password()
    replace_password(account, temporary_password, temporary=True)
    audit_account_action(db, admin, AuditAction.PASSWORD_RESET, account)
    return temporary_password


async def unlock_staff_account(db: AsyncSession, redis: Redis, admin: User, account: User) -> None:
    """End a login lock early and forget earlier failed logins, and audit it. The caller commits."""
    await clear_lock(redis, account.email)
    audit_account_action(db, admin, AuditAction.ACCOUNT_UNLOCKED, account)
