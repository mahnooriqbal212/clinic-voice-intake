"""Tests for the /auth endpoints on the real app (real Postgres)."""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import httpx2
import jwt
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import AuditAction, UserRole
from app.db.session import get_db
from app.errors import UnauthorizedError
from app.main import app
from app.security.passwords import PASSWORD_MAX_LENGTH
from app.security.tokens import create_access_token
from app.services.auth import LOGIN_FAILED_MESSAGE, SESSION_ENDED_MESSAGE, ensure_session_still_open
from tests.conftest import FAKE_ENV
from tests.db_rows import add_user, audit_entries

pytestmark = pytest.mark.anyio

PASSWORD = "synthetic-password-123"
EXPIRE_MINUTES = int(FAKE_ENV["JWT_EXPIRE_MINUTES"])


@pytest.fixture
async def client(db) -> AsyncGenerator[httpx2.AsyncClient, None]:
    async def use_test_db() -> AsyncGenerator[AsyncSession, None]:
        yield db

    app.dependency_overrides[get_db] = use_test_db
    try:
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test") as http:
            yield http
    finally:
        app.dependency_overrides.clear()


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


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
    assert body["user"] == {"id": str(doctor.id), "email": doctor.email, "full_name": doctor.full_name, "role": "doctor"}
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
    assert "password" not in text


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


# --- docs ---


def test_docs_offer_bearer_authorize_and_the_auth_endpoints():
    schema = app.openapi()
    assert {"/auth/login", "/auth/me", "/auth/refresh", "/auth/logout"} <= set(schema["paths"])
    assert schema["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
