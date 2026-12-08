"""Tests for the Redis client, its timeouts and the 503 reply when Redis is down."""

import logging
import time

import httpx2
import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from app.db.redis import (
    COMMAND_TIMEOUT_SECONDS,
    CONNECT_TIMEOUT_SECONDS,
    RedisClient,
    close_redis,
    get_redis,
    register_redis_error_handler,
)
from app.errors import register_error_handlers

pytestmark = pytest.mark.anyio

CLOSED_PORT_URL = "redis://:fake@127.0.0.1:1/0"  # nothing listens on port 1


def build_test_app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    register_redis_error_handler(app)

    @app.get("/ping/{token_id}")
    async def ping(token_id: str, redis: RedisClient) -> dict[str, bool]:
        return {"pong": await redis.ping()}

    return app


async def test_client_is_made_once_with_timeouts():
    client = get_redis()
    assert client is get_redis()
    options = client.connection_pool.connection_kwargs
    assert options["socket_connect_timeout"] == CONNECT_TIMEOUT_SECONDS
    assert options["socket_timeout"] == COMMAND_TIMEOUT_SECONDS
    assert options["decode_responses"] is True
    await close_redis()
    assert get_redis.cache_info().currsize == 0


async def test_test_redis_works(redis):
    await redis.set("test:hello", "world", ex=10)
    assert await redis.get("test:hello") == "world"


async def test_redis_down_gives_a_quick_error():
    client = Redis.from_url(CLOSED_PORT_URL, socket_connect_timeout=CONNECT_TIMEOUT_SECONDS)
    start = time.perf_counter()
    with pytest.raises(RedisConnectionError):
        await client.ping()
    await client.aclose()
    assert time.perf_counter() - start < 10


async def test_redis_down_replies_503_and_logs_no_keys(caplog):
    app = build_test_app()
    down = Redis.from_url(CLOSED_PORT_URL)
    app.dependency_overrides[get_redis] = lambda: down
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test") as http:
        with caplog.at_level(logging.ERROR):
            response = await http.get("/ping/secret-token-id")
    await down.aclose()

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"
    assert "GET /ping/{token_id}" in caplog.text
    assert "secret-token-id" not in caplog.text
