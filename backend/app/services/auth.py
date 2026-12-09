"""Checking a staff login.

Every failure (unknown email, wrong password, disabled account) gives the same message and takes about the
same time, so the reply never reveals which emails have accounts. Every attempt is written to the audit log.
Before any password check, the login guard applies the per-IP attempt limit and the per-email lock.
"""

from datetime import UTC, datetime, timedelta
from typing import NoReturn

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import ActorRole, AuditAction, User
from app.db.models.user import clean_email
from app.errors import BadRequestError, UnauthorizedError
from app.security.passwords import hash_password, needs_rehash, verify_dummy_password, verify_password
from app.services.audit import actor_role_for, record_audit, record_staff_action
from app.services.login_guard import clear_failures, ensure_email_not_locked, ensure_ip_allowed, record_failure

LOGIN_FAILED_MESSAGE = "Email or password is incorrect."
SESSION_ENDED_MESSAGE = "Your session has ended. Please log in again."
WRONG_CURRENT_PASSWORD_MESSAGE = "Your current password is incorrect."
SAME_PASSWORD_MESSAGE = "Please choose a password different from your current one."


async def find_user_by_email(db: AsyncSession, email: str) -> User | None:
    """Look up a staff account by email (fast: the UNIQUE rule on email gives it an index)."""
    return await db.scalar(select(User).where(User.email == clean_email(email)))


def record_login_problem(db: AsyncSession, action: AuditAction, user: User | None) -> None:
    """Audit a failed login or a new lock. An unknown email is recorded without a user, as the system role,
    and the typed email is never stored."""
    if user is None:
        record_audit(db, action, ActorRole.SYSTEM)
    else:
        record_audit(db, action, actor_role_for(user), user.id, target_type="user", target_id=user.id)


async def refuse_login(db: AsyncSession, redis: Redis, email: str, user: User | None) -> NoReturn:
    """Count the failure (which may start a lock), audit it, save, and stop with the one shared message."""
    lock_started = await record_failure(redis, email)
    record_login_problem(db, AuditAction.LOGIN_FAILED, user)
    if lock_started:
        record_login_problem(db, AuditAction.ACCOUNT_LOCKED, user)
    await db.commit()
    raise UnauthorizedError(LOGIN_FAILED_MESSAGE)


def upgrade_hash_if_needed(user: User, password: str) -> None:
    """If the stored hash used older, weaker settings, replace it while the real password is at hand."""
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)


async def authenticate(db: AsyncSession, redis: Redis, email: str, password: str, client_ip: str) -> User:
    """Return the staff member if the email and password are right and the account is active.

    Order: IP limit and email lock first (429), then the password, then is_active. The password is checked
    before is_active, so a disabled account takes as long to refuse as any other.
    """
    await ensure_ip_allowed(redis, client_ip)
    await ensure_email_not_locked(redis, email)

    user = await find_user_by_email(db, email)
    if user is None:
        verify_dummy_password(password)
        await refuse_login(db, redis, email, None)
    if not verify_password(password, user.password_hash) or not user.is_active:
        await refuse_login(db, redis, email, user)

    await clear_failures(redis, email)
    upgrade_hash_if_needed(user, password)
    record_staff_action(db, user, AuditAction.LOGIN_SUCCEEDED)
    await db.commit()
    return user


def ensure_session_still_open(auth_time: datetime, now: datetime | None = None) -> None:
    """Refuse to renew a token once SESSION_MAX_HOURS have passed since the password was typed."""
    now = now or datetime.now(UTC)
    if now - auth_time > timedelta(hours=get_settings().session_max_hours):
        raise UnauthorizedError(SESSION_ENDED_MESSAGE)


def cut_off_existing_tokens(user: User, now: datetime | None = None) -> None:
    """Make every token issued to this account so far stop working on its next request.

    Stored in whole seconds, like a token's issue time, so a token issued right after this call still works.
    """
    user.tokens_valid_after = (now or datetime.now(UTC)).replace(microsecond=0)


def replace_password(user: User, password: str, temporary: bool) -> None:
    """Store the hash of a new password and end every earlier token of the account.

    A temporary password (set by admin) must be replaced by the person at their next login.
    """
    user.password_hash = hash_password(password)
    user.must_change_password = temporary
    cut_off_existing_tokens(user)


async def check_current_password(db: AsyncSession, redis: Redis, user: User, password: str) -> None:
    """Refuse (400) a wrong current password.

    Wrong guesses count toward the same per-email lock as failed logins, so someone holding a stolen token
    cannot use this endpoint to guess the password without limit.
    """
    await ensure_email_not_locked(redis, user.email)
    if verify_password(password, user.password_hash):
        return
    if await record_failure(redis, user.email):
        record_login_problem(db, AuditAction.ACCOUNT_LOCKED, user)
        await db.commit()
    raise BadRequestError(WRONG_CURRENT_PASSWORD_MESSAGE)


async def change_own_password(
    db: AsyncSession, redis: Redis, user: User, current_password: str, new_password: str
) -> None:
    """Replace a staff member's own password and audit it. The caller commits."""
    await check_current_password(db, redis, user, current_password)
    if new_password == current_password:
        raise BadRequestError(SAME_PASSWORD_MESSAGE)
    replace_password(user, new_password, temporary=False)
    await clear_failures(redis, user.email)
    record_staff_action(db, user, AuditAction.PASSWORD_CHANGED, target_type="user", target_id=user.id)
