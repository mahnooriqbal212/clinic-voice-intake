"""Tests for the logout blocklist (real Redis), directly and through the real app."""

import uuid
from datetime import timedelta

import httpx2
import pytest
from redis.asyncio import Redis

from app.db.models import UserRole
from app.db.redis import get_redis
from app.main import app
from app.security.blocklist import BLOCKLIST_PREFIX, block_token, blocklist_key, is_token_blocked, seconds_left
from app.security.tokens import create_access_token, decode_access_token
from tests.db_rows import add_user

pytestmark = pytest.mark.anyio


def claims_for_new_token():
    return decode_access_token(create_access_token(uuid.uuid4(), UserRole.DOCTOR))


@pytest.fixture
def client(app_client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    return app_client


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- the blocklist itself ---


def test_key_follows_the_naming_pattern():
    assert blocklist_key("abc") == "auth:blocklist:abc"


def test_seconds_left():
    claims = claims_for_new_token()
    assert seconds_left(claims, now=claims.expires_at - timedelta(seconds=90)) == 90
    assert seconds_left(claims, now=claims.expires_at + timedelta(seconds=5)) == 0


async def test_blocked_token_is_found_and_expires_with_the_token(redis):
    claims = claims_for_new_token()
    assert not await is_token_blocked(redis, claims.token_id)

    await block_token(redis, claims)
    assert await is_token_blocked(redis, claims.token_id)
    ttl = await redis.ttl(blocklist_key(claims.token_id))
    assert 0 < ttl <= seconds_left(claims)


async def test_already_expired_token_needs_no_entry(redis):
    claims = claims_for_new_token()
    await block_token(redis, claims, now=claims.expires_at + timedelta(seconds=1))
    assert await redis.keys(f"{BLOCKLIST_PREFIX}*") == []


async def test_blocking_one_token_leaves_others_working(redis):
    first, second = claims_for_new_token(), claims_for_new_token()
    await block_token(redis, first)
    assert not await is_token_blocked(redis, second.token_id)


# --- through the app ---


async def test_logged_out_token_stops_working_at_once(client, db):
    doctor = await add_user(db)
    token = create_access_token(doctor.id, doctor.role)
    other_device_token = create_access_token(doctor.id, doctor.role)

    assert (await client.post("/auth/logout", headers=bearer(token))).status_code == 204
    assert (await client.get("/auth/me", headers=bearer(token))).status_code == 401
    assert (await client.post("/auth/refresh", headers=bearer(token))).status_code == 401
    assert (await client.get("/auth/me", headers=bearer(other_device_token))).status_code == 200


async def test_redis_down_blocks_every_staff_request(client, db):
    doctor = await add_user(db)
    down = Redis.from_url("redis://:fake@127.0.0.1:1/0")
    app.dependency_overrides[get_redis] = lambda: down
    try:
        response = await client.get("/auth/me", headers=bearer(create_access_token(doctor.id, doctor.role)))
    finally:
        await down.aclose()
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"
