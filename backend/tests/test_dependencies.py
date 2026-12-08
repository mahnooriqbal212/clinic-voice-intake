"""Tests for get_current_user and require_role, through real HTTP calls on a small test app (real Postgres)."""

import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Annotated

import httpx2
import pytest
from fastapi import Depends, FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User, UserRole
from app.db.redis import get_redis
from app.db.session import get_db
from app.errors import register_error_handlers
from app.security.dependencies import CurrentUser, require_role
from app.security.tokens import create_access_token
from tests.conftest import FAKE_ENV
from tests.db_rows import add_user

pytestmark = pytest.mark.anyio

ADMIN, DOCTOR, RECEPTIONIST = UserRole.ADMIN, UserRole.DOCTOR, UserRole.RECEPTIONIST
# Each test endpoint and the roles allowed through it
ROUTE_ROLES: dict[str, frozenset[UserRole]] = {
    "/admin-only": frozenset({ADMIN}),
    "/doctor-only": frozenset({DOCTOR}),
    "/reception-only": frozenset({RECEPTIONIST}),
    "/any-staff": frozenset(UserRole),
}
ROLE_MATRIX = [(role, path) for role in UserRole for path in ROUTE_ROLES]


def build_test_app(db: AsyncSession, redis: Redis) -> FastAPI:
    """An app with one endpoint per entry in ROUTE_ROLES, plus /me, using the test database and Redis."""
    app = FastAPI()
    register_error_handlers(app)

    async def use_test_db() -> AsyncGenerator[AsyncSession, None]:
        yield db

    app.dependency_overrides[get_db] = use_test_db
    app.dependency_overrides[get_redis] = lambda: redis

    for path, roles in ROUTE_ROLES.items():

        async def endpoint(user: Annotated[User, Depends(require_role(*roles))]) -> dict[str, str]:
            return {"role": user.role.value}

        app.add_api_route(path, endpoint)

    @app.get("/me")
    async def me(user: CurrentUser) -> dict[str, str]:
        return {"id": str(user.id)}

    return app


@pytest.fixture
async def client(db, redis) -> AsyncGenerator[httpx2.AsyncClient, None]:
    transport = httpx2.ASGITransport(app=build_test_app(db, redis))
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def token_for(user: User) -> dict[str, str]:
    return bearer(create_access_token(user.id, user.role))


def assert_unauthorized(response: httpx2.Response) -> None:
    assert response.status_code == 401
    assert response.json() == {"error": {"code": "unauthorized", "message": "Please log in again."}}
    assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_valid_token_reaches_the_endpoint(client, db):
    doctor = await add_user(db, role=DOCTOR)
    response = await client.get("/me", headers=token_for(doctor))
    assert response.status_code == 200
    assert response.json() == {"id": str(doctor.id)}


async def test_missing_token_is_unauthorized(client):
    assert_unauthorized(await client.get("/me"))


async def test_other_auth_scheme_is_unauthorized(client):
    assert_unauthorized(await client.get("/me", headers={"Authorization": "Basic dXNlcjpwYXNz"}))


async def test_garbage_token_is_unauthorized(client):
    assert_unauthorized(await client.get("/me", headers=bearer("not.a.token")))


async def test_expired_token_is_unauthorized(client, db):
    doctor = await add_user(db)
    old = datetime.now(UTC) - timedelta(minutes=int(FAKE_ENV["JWT_EXPIRE_MINUTES"]) + 1)
    assert_unauthorized(await client.get("/me", headers=bearer(create_access_token(doctor.id, DOCTOR, now=old))))


async def test_token_for_an_unknown_user_is_unauthorized(client):
    assert_unauthorized(await client.get("/me", headers=bearer(create_access_token(uuid.uuid4(), ADMIN))))


async def test_disabled_account_is_blocked_at_once(client, db):
    doctor = await add_user(db)
    headers = token_for(doctor)
    assert (await client.get("/me", headers=headers)).status_code == 200

    doctor.is_active = False
    await db.flush()
    assert_unauthorized(await client.get("/me", headers=headers))


@pytest.mark.parametrize(("role", "path"), ROLE_MATRIX)
async def test_each_role_reaches_only_its_own_endpoints(client, db, role, path):
    user = await add_user(db, role=role)
    response = await client.get(path, headers=token_for(user))

    if role in ROUTE_ROLES[path]:
        assert response.status_code == 200
        assert response.json() == {"role": role.value}
    else:
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "forbidden"


async def test_role_comes_from_the_database_not_the_token(client, db):
    user = await add_user(db, role=DOCTOR)
    headers = token_for(user)  # the token still says "doctor"
    user.role = RECEPTIONIST
    await db.flush()

    assert (await client.get("/doctor-only", headers=headers)).status_code == 403
    assert (await client.get("/reception-only", headers=headers)).status_code == 200


async def test_token_claiming_a_higher_role_gains_nothing(client, db):
    receptionist = await add_user(db, role=RECEPTIONIST)
    lying_token = create_access_token(receptionist.id, ADMIN)  # validly signed, but the account is not admin
    assert (await client.get("/admin-only", headers=bearer(lying_token))).status_code == 403


def test_require_role_needs_at_least_one_role():
    with pytest.raises(ValueError, match="at least one role"):
        require_role()
