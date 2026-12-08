"""Tests for the first-admin seed script (real Postgres)."""

import pytest

from app.config import PLACEHOLDER, Settings
from app.db.models import ActorRole, AuditAction, UserRole
from app.security.passwords import PASSWORD_MAX_LENGTH, verify_password
from app.seed_admin import (
    ADMIN_FULL_NAME,
    MIN_ADMIN_PASSWORD_LENGTH,
    SeedError,
    SeedResult,
    run,
    seed_admin,
)
from app.services.auth import find_user_by_email
from tests.db_rows import add_user, audit_entries

pytestmark = pytest.mark.anyio

ADMIN_EMAIL = "Admin@Clinic.test"
ADMIN_PASSWORD = "synthetic-admin-password"


def admin_settings(monkeypatch, email: str | None = ADMIN_EMAIL, password: str | None = ADMIN_PASSWORD) -> Settings:
    for name, value in {"ADMIN_EMAIL": email, "ADMIN_PASSWORD": password}.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    return Settings()


async def test_creates_the_admin_with_a_hashed_password_and_an_audit_entry(db, monkeypatch):
    assert await seed_admin(db, admin_settings(monkeypatch)) == SeedResult.CREATED

    admin = await find_user_by_email(db, ADMIN_EMAIL)
    assert (admin.email, admin.role, admin.full_name, admin.is_active) == (
        "admin@clinic.test",
        UserRole.ADMIN,
        ADMIN_FULL_NAME,
        True,
    )
    assert admin.password_hash != ADMIN_PASSWORD
    assert verify_password(ADMIN_PASSWORD, admin.password_hash)

    [entry] = await audit_entries(db)
    assert (entry.action, entry.actor_role, entry.user_id) == (AuditAction.ACCOUNT_CREATED, ActorRole.SYSTEM, None)
    assert (entry.target_type, entry.target_id) == ("user", admin.id)


async def test_second_run_changes_nothing_and_keeps_the_password(db, monkeypatch):
    await seed_admin(db, admin_settings(monkeypatch))
    first_hash = (await find_user_by_email(db, ADMIN_EMAIL)).password_hash

    result = await seed_admin(db, admin_settings(monkeypatch, password="a-different-password-456"))
    assert result == SeedResult.ALREADY_EXISTS
    assert (await find_user_by_email(db, ADMIN_EMAIL)).password_hash == first_hash
    assert len(await audit_entries(db)) == 1


async def test_email_of_a_non_admin_account_is_refused(db, monkeypatch):
    doctor = await add_user(db, role=UserRole.DOCTOR)
    with pytest.raises(SeedError, match="not an admin"):
        await seed_admin(db, admin_settings(monkeypatch, email=doctor.email))
    assert doctor.role == UserRole.DOCTOR


@pytest.mark.parametrize(
    ("email", "password", "problem"),
    [
        (None, ADMIN_PASSWORD, "ADMIN_EMAIL"),
        ("not-an-email", ADMIN_PASSWORD, "ADMIN_EMAIL"),
        (ADMIN_EMAIL, None, "ADMIN_PASSWORD is missing"),
        (ADMIN_EMAIL, PLACEHOLDER, PLACEHOLDER),
        (ADMIN_EMAIL, f"{PLACEHOLDER}-but-longer", PLACEHOLDER),
        (ADMIN_EMAIL, "s" * (MIN_ADMIN_PASSWORD_LENGTH - 1), "characters long"),
        (ADMIN_EMAIL, "s" * (PASSWORD_MAX_LENGTH + 1), "characters long"),
    ],
)
async def test_unsafe_settings_are_refused_and_nothing_is_created(db, monkeypatch, email, password, problem):
    with pytest.raises(SeedError, match=problem):
        await seed_admin(db, admin_settings(monkeypatch, email=email, password=password))
    assert await audit_entries(db) == []


async def test_error_message_never_shows_the_password(db, monkeypatch):
    short_password = "Qz7-short"
    with pytest.raises(SeedError) as caught:
        await seed_admin(db, admin_settings(monkeypatch, password=short_password))
    assert short_password not in str(caught.value)


async def test_command_exits_with_1_and_a_clear_message_when_a_setting_is_missing(monkeypatch, capsys):
    admin_settings(monkeypatch, email=None)
    assert await run() == 1
    assert "Admin not created: ADMIN_EMAIL" in capsys.readouterr().err
