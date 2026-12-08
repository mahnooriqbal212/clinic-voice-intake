"""Checking a staff login.

Every failure (unknown email, wrong password, disabled account) gives the same message and takes about the
same time, so the reply never reveals which emails have accounts. Every attempt is written to the audit log.
"""

from datetime import UTC, datetime, timedelta
from typing import NoReturn

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import ActorRole, AuditAction, User
from app.db.models.user import clean_email
from app.errors import UnauthorizedError
from app.security.passwords import hash_password, needs_rehash, verify_dummy_password, verify_password
from app.services.audit import record_audit, record_staff_action

LOGIN_FAILED_MESSAGE = "Email or password is incorrect."
SESSION_ENDED_MESSAGE = "Your session has ended. Please log in again."


async def find_user_by_email(db: AsyncSession, email: str) -> User | None:
    """Look up a staff account by email (fast: the UNIQUE rule on email gives it an index)."""
    return await db.scalar(select(User).where(User.email == clean_email(email)))


async def refuse_login(db: AsyncSession, user: User | None) -> NoReturn:
    """Record the failed attempt, save it, and stop with the one shared message.

    An unknown email is recorded without a user and with the system role; the typed email is never stored.
    """
    if user is None:
        record_audit(db, AuditAction.LOGIN_FAILED, ActorRole.SYSTEM)
    else:
        record_staff_action(db, user, AuditAction.LOGIN_FAILED)
    await db.commit()
    raise UnauthorizedError(LOGIN_FAILED_MESSAGE)


def upgrade_hash_if_needed(user: User, password: str) -> None:
    """If the stored hash used older, weaker settings, replace it while the real password is at hand."""
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)


async def authenticate(db: AsyncSession, email: str, password: str) -> User:
    """Return the staff member if the email and password are right and the account is active.

    The password is checked before is_active, so a disabled account takes as long to refuse as any other.
    """
    user = await find_user_by_email(db, email)
    if user is None:
        verify_dummy_password(password)
        await refuse_login(db, None)
    if not verify_password(password, user.password_hash) or not user.is_active:
        await refuse_login(db, user)

    upgrade_hash_if_needed(user, password)
    record_staff_action(db, user, AuditAction.LOGIN_SUCCEEDED)
    await db.commit()
    return user


def ensure_session_still_open(auth_time: datetime, now: datetime | None = None) -> None:
    """Refuse to renew a token once SESSION_MAX_HOURS have passed since the password was typed."""
    now = now or datetime.now(UTC)
    if now - auth_time > timedelta(hours=get_settings().session_max_hours):
        raise UnauthorizedError(SESSION_ENDED_MESSAGE)
