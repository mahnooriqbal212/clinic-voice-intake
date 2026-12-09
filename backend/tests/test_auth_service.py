"""Tests for checking a staff login (real Postgres)."""

from datetime import UTC, datetime

import pytest
from argon2 import PasswordHasher

import app.services.auth as auth_service
from app.db.models import ActorRole, AuditAction, UserRole
from app.errors import UnauthorizedError
from app.security.passwords import verify_password
from app.services.auth import LOGIN_FAILED_MESSAGE, authenticate, cut_off_existing_tokens, replace_password
from tests.db_rows import add_user, audit_entries

pytestmark = pytest.mark.anyio

PASSWORD = "synthetic-password-123"
TEST_IP = "203.0.113.7"  # an address reserved for documentation and tests


async def log_in(db, redis, email: str, password: str):
    return await authenticate(db, redis, email, password, TEST_IP)


async def assert_login_refused(db, redis, email: str, password: str) -> None:
    with pytest.raises(UnauthorizedError) as caught:
        await log_in(db, redis, email, password)
    assert caught.value.message == LOGIN_FAILED_MESSAGE


async def test_right_email_and_password_logs_in(db, redis):
    doctor = await add_user(db, role=UserRole.DOCTOR, password=PASSWORD)
    assert await log_in(db, redis, doctor.email, PASSWORD) is doctor

    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id, entry.actor_role) == (AuditAction.LOGIN_SUCCEEDED, doctor.id, ActorRole.DOCTOR)


async def test_email_is_matched_whatever_the_case_and_spaces(db, redis):
    doctor = await add_user(db, password=PASSWORD)
    assert await log_in(db, redis, f"  {doctor.email.upper()} ", PASSWORD) is doctor


async def test_wrong_password_is_refused_and_recorded(db, redis):
    receptionist = await add_user(db, role=UserRole.RECEPTIONIST, password=PASSWORD)
    await assert_login_refused(db, redis, receptionist.email, "wrong-password")

    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id, entry.actor_role) == (
        AuditAction.LOGIN_FAILED,
        receptionist.id,
        ActorRole.RECEPTIONIST,
    )


async def test_unknown_email_is_refused_and_recorded_without_a_user(db, redis):
    await assert_login_refused(db, redis, "nobody@clinic.test", PASSWORD)

    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id, entry.actor_role) == (AuditAction.LOGIN_FAILED, None, ActorRole.SYSTEM)


async def test_unknown_email_still_spends_time_on_a_password_check(db, redis, monkeypatch):
    checked = []
    monkeypatch.setattr(auth_service, "verify_dummy_password", checked.append)
    await assert_login_refused(db, redis, "nobody@clinic.test", PASSWORD)
    assert checked == [PASSWORD]


async def test_disabled_account_is_refused_even_with_the_right_password(db, redis):
    disabled = await add_user(db, is_active=False, password=PASSWORD)
    await assert_login_refused(db, redis, disabled.email, PASSWORD)

    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id) == (AuditAction.LOGIN_FAILED, disabled.id)


async def test_every_failure_gives_the_same_reply(db, redis):
    known = await add_user(db, password=PASSWORD)
    disabled = await add_user(db, is_active=False, password=PASSWORD)
    replies = set()
    for email, password in [("nobody@clinic.test", PASSWORD), (known.email, "wrong"), (disabled.email, PASSWORD)]:
        with pytest.raises(UnauthorizedError) as caught:
            await log_in(db, redis, email, password)
        replies.add((caught.value.status_code, caught.value.to_dict()["error"]["message"]))
    assert len(replies) == 1


async def test_weak_old_hash_is_upgraded_at_login(db, redis):
    doctor = await add_user(db)
    weak_hash = PasswordHasher(time_cost=1, memory_cost=8192).hash(PASSWORD)
    doctor.password_hash = weak_hash
    await db.flush()

    await log_in(db, redis, doctor.email, PASSWORD)
    assert doctor.password_hash != weak_hash
    assert doctor.password_hash.startswith("$argon2id$v=19$m=65536,t=3")
    assert verify_password(PASSWORD, doctor.password_hash)


async def test_cutoff_is_stored_in_whole_seconds(db):
    user = await add_user(db)
    cut_off_existing_tokens(user, now=datetime(2026, 12, 8, 10, 0, 5, 987654, tzinfo=UTC))
    assert user.tokens_valid_after == datetime(2026, 12, 8, 10, 0, 5, tzinfo=UTC)


@pytest.mark.parametrize("temporary", [True, False])
async def test_replace_password_sets_the_hash_flag_and_cutoff(db, temporary):
    user = await add_user(db)
    replace_password(user, "synthetic-new-password", temporary=temporary)

    assert verify_password("synthetic-new-password", user.password_hash)
    assert user.must_change_password is temporary
    assert user.tokens_valid_after is not None
