"""Tests for the /auth endpoints on the real app (real Postgres)."""

from datetime import UTC, datetime, timedelta

import httpx2
import jwt
import pytest

from app.config import get_settings
from app.db.models import AuditAction, UserRole
from app.errors import UnauthorizedError
from app.main import app
from app.security.passwords import PASSWORD_MAX_LENGTH, verify_password
from app.security.tokens import create_access_token
from app.services.auth import (
    LOGIN_FAILED_MESSAGE,
    SAME_PASSWORD_MESSAGE,
    SESSION_ENDED_MESSAGE,
    WRONG_CURRENT_PASSWORD_MESSAGE,
    ensure_session_still_open,
)
from app.services.login_guard import failures_key
from tests.auth_helpers import bearer, token_for
from tests.conftest import FAKE_ENV
from tests.db_rows import add_user, audit_entries

pytestmark = pytest.mark.anyio

PASSWORD = "synthetic-password-123"
NEW_PASSWORD = "a-brand-new-synthetic-password"
EXPIRE_MINUTES = int(FAKE_ENV["JWT_EXPIRE_MINUTES"])


@pytest.fixture
def client(app_client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    return app_client


def read_claims(token: str) -> dict:
    return jwt.decode(token, options={"verify_signature": False})


async def log_in(client: httpx2.AsyncClient, email: str, password: str = PASSWORD) -> httpx2.Response:
    return await client.post("/auth/login", json={"email": email, "password": password})


# --- login ---


async def test_login_returns_a_working_token_and_the_profile(client, db):
    doctor = await add_user(db, role=UserRole.DOCTOR, password=PASSWORD)
    before = datetime.now(UTC).replace(microsecond=0)
    response = await log_in(client, doctor.email)

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["user"] == {
        "id": str(doctor.id), "email": doctor.email, "full_name": doctor.full_name, "role": "doctor",
        "must_change_password": False,
    }
    expires_at = datetime.fromisoformat(body["expires_at"])
    assert before + timedelta(minutes=EXPIRE_MINUTES) <= expires_at <= before + timedelta(minutes=EXPIRE_MINUTES, seconds=2)
    assert datetime.fromtimestamp(read_claims(body["access_token"])["exp"], UTC) == expires_at

    me = await client.get("/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["id"] == str(doctor.id)


async def test_login_reply_never_contains_the_password_or_hash(client, db):
    doctor = await add_user(db, password=PASSWORD)
    text = (await log_in(client, doctor.email)).text
    assert PASSWORD not in text
    assert "argon2" not in text
    assert "password_hash" not in text


async def test_wrong_password_gives_the_shared_401(client, db):
    doctor = await add_user(db, password=PASSWORD)
    response = await log_in(client, doctor.email, "wrong-password")
    assert response.status_code == 401
    assert response.json() == {"error": {"code": "unauthorized", "message": LOGIN_FAILED_MESSAGE}}
    assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_unknown_email_gives_the_same_401(client):
    response = await log_in(client, "nobody@clinic.test")
    assert response.status_code == 401
    assert response.json()["error"]["message"] == LOGIN_FAILED_MESSAGE


async def test_oversized_password_is_refused_without_echoing_it(client):
    huge = "x" * (PASSWORD_MAX_LENGTH + 1)
    response = await log_in(client, "someone@clinic.test", huge)
    assert response.status_code == 422
    assert huge not in response.text
    assert response.json()["error"]["fields"][0]["field"] == "body.password"


async def test_missing_fields_are_refused(client):
    response = await client.post("/auth/login", json={})
    assert response.status_code == 422
    assert {item["field"] for item in response.json()["error"]["fields"]} == {"body.email", "body.password"}


# --- me ---


async def test_me_without_a_token_is_unauthorized(client):
    assert (await client.get("/auth/me")).status_code == 401


# --- refresh ---


async def test_refresh_gives_a_new_token_and_keeps_the_login_time(client, db):
    doctor = await add_user(db)
    logged_in_at = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=2)
    old_token = create_access_token(doctor.id, doctor.role, auth_time=logged_in_at)

    response = await client.post("/auth/refresh", headers=bearer(old_token))
    assert response.status_code == 200
    new_token = response.json()["access_token"]
    old, new = read_claims(old_token), read_claims(new_token)
    assert new["jti"] != old["jti"]
    assert new["auth_time"] == old["auth_time"] == int(logged_in_at.timestamp())
    assert (await client.get("/auth/me", headers=bearer(new_token))).status_code == 200


async def test_refresh_after_the_session_limit_is_refused(client, db):
    doctor = await add_user(db)
    too_long_ago = datetime.now(UTC) - timedelta(hours=get_settings().session_max_hours, minutes=1)
    token = create_access_token(doctor.id, doctor.role, auth_time=too_long_ago)  # the token itself is still valid

    response = await client.post("/auth/refresh", headers=bearer(token))
    assert response.status_code == 401
    assert response.json()["error"]["message"] == SESSION_ENDED_MESSAGE


async def test_refresh_for_a_disabled_account_is_refused(client, db):
    doctor = await add_user(db)
    token = create_access_token(doctor.id, doctor.role)
    doctor.is_active = False
    await db.flush()
    assert (await client.post("/auth/refresh", headers=bearer(token))).status_code == 401


async def test_refresh_uses_the_role_the_account_has_now(client, db):
    user = await add_user(db, role=UserRole.DOCTOR)
    token = create_access_token(user.id, UserRole.DOCTOR)
    user.role = UserRole.RECEPTIONIST
    await db.flush()

    response = await client.post("/auth/refresh", headers=bearer(token))
    assert read_claims(response.json()["access_token"])["role"] == "receptionist"
    assert response.json()["user"]["role"] == "receptionist"


def test_session_limit_boundary():
    login_time = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
    limit = timedelta(hours=get_settings().session_max_hours)
    ensure_session_still_open(login_time, now=login_time + limit)  # exactly at the limit: still open
    with pytest.raises(UnauthorizedError):
        ensure_session_still_open(login_time, now=login_time + limit + timedelta(seconds=1))


# --- logout ---


async def test_logout_is_recorded(client, db):
    receptionist = await add_user(db, role=UserRole.RECEPTIONIST)
    response = await client.post("/auth/logout", headers=bearer(create_access_token(receptionist.id, receptionist.role)))
    assert response.status_code == 204
    assert response.content == b""

    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id) == (AuditAction.LOGOUT, receptionist.id)


async def test_logout_without_a_token_is_unauthorized(client):
    assert (await client.post("/auth/logout")).status_code == 401


# --- change password ---


async def add_user_with_temporary_password(db):
    user = await add_user(db, role=UserRole.RECEPTIONIST, password=PASSWORD)
    user.must_change_password = True
    await db.flush()
    return user


async def change_password(client, headers, current=PASSWORD, new=NEW_PASSWORD) -> httpx2.Response:
    return await client.post(
        "/auth/change-password", headers=headers, json={"current_password": current, "new_password": new}
    )


async def test_login_tells_the_app_a_new_password_is_needed(client, db):
    user = await add_user_with_temporary_password(db)
    body = (await log_in(client, user.email)).json()
    assert body["user"]["must_change_password"] is True

    me = await client.get("/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["must_change_password"] is True


async def test_change_password_replaces_the_password_and_the_token(client, db):
    user = await add_user_with_temporary_password(db)
    old_headers = bearer((await log_in(client, user.email)).json()["access_token"])

    response = await change_password(client, old_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["user"]["must_change_password"] is False
    assert (await client.get("/auth/me", headers=bearer(body["access_token"]))).status_code == 200
    assert (await client.get("/auth/me", headers=old_headers)).status_code == 401
    assert verify_password(NEW_PASSWORD, user.password_hash)
    assert (await log_in(client, user.email)).status_code == 401
    assert (await log_in(client, user.email, NEW_PASSWORD)).status_code == 200


async def test_change_password_keeps_the_original_login_time(client, db):
    user = await add_user(db, password=PASSWORD)
    old_token = (await log_in(client, user.email)).json()["access_token"]
    new_token = (await change_password(client, bearer(old_token))).json()["access_token"]
    assert read_claims(new_token)["auth_time"] == read_claims(old_token)["auth_time"]


async def test_change_password_is_audited(client, db):
    user = await add_user(db, password=PASSWORD)
    await change_password(client, token_for(user))

    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id, entry.target_type, entry.target_id) == (
        AuditAction.PASSWORD_CHANGED, user.id, "user", user.id
    )


async def test_wrong_current_password_is_refused_and_counted(client, db, redis):
    user = await add_user(db, password=PASSWORD)
    response = await change_password(client, token_for(user), current="not-my-password")

    assert response.status_code == 400
    assert response.json()["error"]["message"] == WRONG_CURRENT_PASSWORD_MESSAGE
    assert verify_password(PASSWORD, user.password_hash)
    assert await redis.get(failures_key(user.email)) == "1"


async def test_repeated_wrong_current_passwords_lock_the_account(client, db):
    user = await add_user(db, password=PASSWORD)
    headers = token_for(user)
    for _ in range(get_settings().login_max_failures):
        assert (await change_password(client, headers, current="not-my-password")).status_code == 400

    assert (await change_password(client, headers)).status_code == 429
    assert (await log_in(client, user.email)).status_code == 429
    assert AuditAction.ACCOUNT_LOCKED in [entry.action for entry in await audit_entries(db)]


async def test_new_password_must_differ_from_the_current_one(client, db):
    user = await add_user(db, password=PASSWORD)
    response = await change_password(client, token_for(user), new=PASSWORD)
    assert response.status_code == 400
    assert response.json()["error"]["message"] == SAME_PASSWORD_MESSAGE


async def test_short_new_password_is_refused_without_echoing_it(client, db):
    user = await add_user(db, password=PASSWORD)
    response = await change_password(client, token_for(user), new="short-pw")
    assert response.status_code == 422
    assert response.json()["error"]["fields"][0]["field"] == "body.new_password"
    assert "short-pw" not in response.text


async def test_change_password_needs_a_login(client):
    assert (await change_password(client, {})).status_code == 401


# --- docs ---


def test_docs_offer_bearer_authorize_and_the_auth_endpoints():
    schema = app.openapi()
    assert {"/auth/login", "/auth/me", "/auth/refresh", "/auth/change-password", "/auth/logout"} <= set(schema["paths"])
    assert schema["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
