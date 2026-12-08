"""Create the first admin account from ADMIN_EMAIL and ADMIN_PASSWORD.

Run inside the backend container:  python -m app.seed_admin

Safe to run any number of times: if the admin already exists nothing changes, and its password is never
overwritten. Messages never show the email or the password.
"""

import asyncio
import sys
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import PLACEHOLDER, Settings, get_settings
from app.db.models import ActorRole, AuditAction, User, UserRole
from app.db.session import close_engine, get_session_factory
from app.security.passwords import PASSWORD_MAX_LENGTH, hash_password
from app.services.audit import record_audit
from app.services.auth import find_user_by_email

ADMIN_FULL_NAME = "Clinic Admin"
MIN_ADMIN_PASSWORD_LENGTH = 12


class SeedError(Exception):
    """The admin cannot be created; the message says which setting to fix, never its value."""


class SeedResult(StrEnum):
    CREATED = "Admin account created."
    ALREADY_EXISTS = "Admin account already exists. Nothing changed."


def read_admin_credentials(settings: Settings) -> tuple[str, str]:
    """Return the admin email and password, or raise SeedError if either is missing or unsafe."""
    if not settings.admin_email or "@" not in settings.admin_email:
        raise SeedError("ADMIN_EMAIL is missing or is not an email address.")
    if settings.admin_password is None:
        raise SeedError("ADMIN_PASSWORD is missing.")
    password = settings.admin_password.get_secret_value()
    if PLACEHOLDER in password:
        raise SeedError(f"ADMIN_PASSWORD still contains '{PLACEHOLDER}'. Choose a real password.")
    if not MIN_ADMIN_PASSWORD_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        raise SeedError(
            f"ADMIN_PASSWORD must be {MIN_ADMIN_PASSWORD_LENGTH} to {PASSWORD_MAX_LENGTH} characters long."
        )
    return settings.admin_email, password


async def create_admin(db: AsyncSession, email: str, password: str) -> User:
    """Add the admin account and an audit entry saying the system created it."""
    admin = User(email=email, password_hash=hash_password(password), full_name=ADMIN_FULL_NAME, role=UserRole.ADMIN)
    db.add(admin)
    await db.flush()  # gives the new row its place in the database before the audit entry points to it
    record_audit(db, AuditAction.ACCOUNT_CREATED, ActorRole.SYSTEM, target_type="user", target_id=admin.id)
    return admin


async def seed_admin(db: AsyncSession, settings: Settings) -> SeedResult:
    """Create the admin unless it already exists. Refuses if the email belongs to a non-admin account."""
    email, password = read_admin_credentials(settings)
    existing = await find_user_by_email(db, email)
    if existing is not None:
        if existing.role != UserRole.ADMIN:
            raise SeedError("ADMIN_EMAIL already belongs to a staff account that is not an admin.")
        return SeedResult.ALREADY_EXISTS
    await create_admin(db, email, password)
    await db.commit()
    return SeedResult.CREATED


async def run() -> int:
    """Open a database session, seed the admin, print the outcome, and return the exit code (0 = success)."""
    try:
        async with get_session_factory()() as db:
            print(await seed_admin(db, get_settings()))
        return 0
    except SeedError as error:
        print(f"Admin not created: {error}", file=sys.stderr)
        return 1
    finally:
        await close_engine()


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
