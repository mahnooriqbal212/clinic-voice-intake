"""Tests for the login lock and the per-IP login limit (real Redis and Postgres)."""

import pytest
from redis.asyncio import Redis
from starlette.requests import Request

from app.config import get_settings
from app.db.models import AuditAction
from app.db.redis import get_redis
from app.errors import TooManyRequestsError, UnauthorizedError
from app.main import app
from app.security.rate_limit import UNKNOWN_CLIENT, client_ip
from app.services.auth import authenticate
from app.services.login_guard import (
    FAILURES_PREFIX,
    IP_PREFIX,
    LOCK_PREFIX,
    clear_lock,
    email_fingerprint,
    failures_key,
    lock_key,
    lock_seconds_left,
)
from tests.db_rows import add_user, audit_entries

pytestmark = pytest.mark.anyio

PASSWORD = "synthetic-password-123"
TEST_IP = "203.0.113.7"
OTHER_IP = "203.0.113.8"


def use_settings(monkeypatch, **values: str) -> None:
    for name, value in values.items():
        monkeypatch.setenv(name.upper(), value)
    get_settings.cache_clear()


async def fail_login(db, redis, email: str, ip: str = TEST_IP) -> type[Exception]:
    """Try a wrong password and return the kind of refusal."""
    with pytest.raises((UnauthorizedError, TooManyRequestsError)) as caught:
        await authenticate(db, redis, email, "wrong-password", ip)
    return type(caught.value)


async def fail_until_locked(db, redis, email: str) -> None:
    for _ in range(get_settings().login_max_failures):
        assert await fail_login(db, redis, email) is UnauthorizedError


# --- email lock ---


async def test_fifth_failure_locks_and_sixth_attempt_is_refused_even_with_the_right_password(db, redis):
    doctor = await add_user(db, password=PASSWORD)
    await fail_until_locked(db, redis, doctor.email)

    with pytest.raises(TooManyRequestsError) as caught:
        await authenticate(db, redis, doctor.email, PASSWORD, TEST_IP)
    lock_seconds = get_settings().login_lock_minutes * 60
    assert 0 < int(caught.value.headers["Retry-After"]) <= lock_seconds


async def test_lock_is_audited_once(db, redis):
    doctor = await add_user(db, password=PASSWORD)
    await fail_until_locked(db, redis, doctor.email)
    await fail_login(db, redis, doctor.email)  # refused by the lock: no new entries

    actions = [entry.action for entry in await audit_entries(db)]
    assert actions.count(AuditAction.LOGIN_FAILED) == get_settings().login_max_failures
    assert actions.count(AuditAction.ACCOUNT_LOCKED) == 1
    locked = next(entry for entry in await audit_entries(db) if entry.action == AuditAction.ACCOUNT_LOCKED)
    assert (locked.user_id, locked.target_type, locked.target_id) == (doctor.id, "user", doctor.id)


async def test_unknown_email_is_locked_the_same_way(db, redis):
    await fail_until_locked(db, redis, "nobody@clinic.test")
    assert await fail_login(db, redis, "nobody@clinic.test") is TooManyRequestsError

    locked = [entry for entry in await audit_entries(db) if entry.action == AuditAction.ACCOUNT_LOCKED]
    assert [(entry.user_id, entry.target_id) for entry in locked] == [(None, None)]


async def test_lock_matches_the_email_whatever_its_case(db, redis):
    doctor = await add_user(db, password=PASSWORD)
    await fail_until_locked(db, redis, doctor.email)
    assert await fail_login(db, redis, f" {doctor.email.upper()} ") is TooManyRequestsError


async def test_success_clears_earlier_failures(db, redis):
    doctor = await add_user(db, password=PASSWORD)
    for _ in range(get_settings().login_max_failures - 1):
        await fail_login(db, redis, doctor.email)
    await authenticate(db, redis, doctor.email, PASSWORD, TEST_IP)

    for _ in range(get_settings().login_max_failures - 1):
        assert await fail_login(db, redis, doctor.email) is UnauthorizedError


async def test_locking_one_email_leaves_others_alone(db, redis):
    locked, other = await add_user(db, password=PASSWORD), await add_user(db, password=PASSWORD)
    await fail_until_locked(db, redis, locked.email)
    assert await authenticate(db, redis, other.email, PASSWORD, TEST_IP) is other


async def test_lock_ends_by_itself(db, redis):
    doctor = await add_user(db, password=PASSWORD)
    await fail_until_locked(db, redis, doctor.email)
    await redis.delete(lock_key(doctor.email))  # what Redis does by itself when the lock's TTL ends
    assert await authenticate(db, redis, doctor.email, PASSWORD, TEST_IP) is doctor


# --- IP limit ---


async def test_ip_limit_refuses_extra_attempts_from_one_address_only(db, redis, monkeypatch):
    use_settings(monkeypatch, login_ip_max_attempts="3", login_max_failures="10")
    for _ in range(3):
        assert await fail_login(db, redis, "someone@clinic.test") is UnauthorizedError
    assert await fail_login(db, redis, "someone-else@clinic.test") is TooManyRequestsError
    assert await fail_login(db, redis, "someone@clinic.test", ip=OTHER_IP) is UnauthorizedError


# --- what Redis holds ---


async def test_every_key_has_a_ttl_and_no_plain_email(db, redis):
    doctor = await add_user(db, password=PASSWORD)
    await fail_until_locked(db, redis, doctor.email)
    await fail_login(db, redis, "other@clinic.test")

    keys = await redis.keys("auth:*")
    assert {key.split(":")[1] for key in keys} == {"login-ip", "login-lock", "login-failures"}
    for key in keys:
        assert await redis.ttl(key) > 0
        assert "@" not in key
    assert f"{LOCK_PREFIX}{email_fingerprint(doctor.email)}" in keys
    assert f"{IP_PREFIX}{TEST_IP}" in keys
    assert any(key.startswith(FAILURES_PREFIX) for key in keys)


# --- through the app ---


async def test_locked_login_replies_429_with_retry_after(app_client, db, redis):
    doctor = await add_user(db, password=PASSWORD)
    await fail_until_locked(db, redis, doctor.email)

    response = await app_client.post("/auth/login", json={"email": doctor.email, "password": PASSWORD})
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "too_many_requests"
    assert int(response.headers["Retry-After"]) > 0
    assert "access_token" not in response.text


async def test_login_with_redis_down_replies_503(app_client, db):
    doctor = await add_user(db, password=PASSWORD)
    down = Redis.from_url("redis://:fake@127.0.0.1:1/0")
    app.dependency_overrides[get_redis] = lambda: down
    try:
        response = await app_client.post("/auth/login", json={"email": doctor.email, "password": PASSWORD})
    finally:
        await down.aclose()
    assert response.status_code == 503
    assert await audit_entries(db) == []  # nothing happened: no token, no audit entry


# --- client IP ---


def build_request(client: tuple[str, int] | None) -> Request:
    return Request({"type": "http", "method": "POST", "path": "/", "headers": [], "client": client})


def test_client_ip_reads_the_connection_address():
    assert client_ip(build_request(("198.51.100.4", 5000))) == "198.51.100.4"


def test_client_ip_without_a_connection_address():
    assert client_ip(build_request(None)) == UNKNOWN_CLIENT


# --- admin helpers: clear a lock, read lock times ---


async def test_clear_lock_removes_the_lock_and_the_failure_count(redis):
    await redis.set(lock_key("ali@clinic.test"), "1", ex=600)
    await redis.set(failures_key("ali@clinic.test"), "3", ex=600)

    await clear_lock(redis, "Ali@Clinic.test")

    assert await redis.exists(lock_key("ali@clinic.test"), failures_key("ali@clinic.test")) == 0


async def test_cleared_email_can_log_in_again(db, redis):
    user = await add_user(db, password=PASSWORD)
    await fail_until_locked(db, redis, user.email)

    await clear_lock(redis, user.email)
    assert (await authenticate(db, redis, user.email, PASSWORD, TEST_IP)).id == user.id


async def test_lock_seconds_left_reads_every_email_in_order(redis):
    await redis.set(lock_key("locked@clinic.test"), "1", ex=600)

    seconds = await lock_seconds_left(redis, ["free@clinic.test", "locked@clinic.test"])

    assert seconds[0] == 0
    assert 590 <= seconds[1] <= 600


async def test_lock_seconds_left_of_no_emails_is_empty(redis):
    assert await lock_seconds_left(redis, []) == []
