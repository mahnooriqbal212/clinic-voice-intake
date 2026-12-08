"""Async connection to Redis, the fast key-value store for short-lived security data.

Every key the app writes has a TTL (time to live), so Redis deletes it by itself when it is no longer needed.
Key names follow one pattern: <area>:<purpose>:<id>, for example auth:blocklist:<token id>.

If Redis cannot be reached, every security check that needs it fails closed: the request gets a 503
instead of being let through unchecked.
"""

import logging
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialBackoff
from redis.exceptions import RedisError

from app.config import get_settings
from app.errors import ServiceUnavailableError, describe_route, error_response

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 2  # how long to wait for Redis to accept a new connection
COMMAND_TIMEOUT_SECONDS = 2  # how long to wait for an answer to one command
RETRIES = 1  # one more try after a dropped connection or a timeout, then give up
HEALTH_CHECK_SECONDS = 30  # test idle connections before reuse (hosted Redis closes idle ones)


@lru_cache
def get_redis() -> Redis:
    """Create the Redis client once and reuse it. It keeps a small pool of connections inside."""
    return Redis.from_url(
        get_settings().redis_url.get_secret_value(),
        decode_responses=True,  # give back str instead of bytes
        socket_connect_timeout=CONNECT_TIMEOUT_SECONDS,
        socket_timeout=COMMAND_TIMEOUT_SECONDS,
        retry=Retry(ExponentialBackoff(), RETRIES),
        health_check_interval=HEALTH_CHECK_SECONDS,
    )


RedisClient = Annotated[Redis, Depends(get_redis)]  # write `redis: RedisClient` in an endpoint to get the client


async def close_redis() -> None:
    """Close the Redis connections when the app shuts down."""
    if get_redis.cache_info().currsize:
        await get_redis().aclose()
        get_redis.cache_clear()


async def handle_redis_error(request: Request, exc: RedisError) -> JSONResponse:
    """Reply 503 when Redis is down or too slow. Logs the error type only: keys can contain token ids."""
    logger.error("Redis unavailable (%s) on %s", type(exc).__name__, describe_route(request))
    unavailable = ServiceUnavailableError()
    return error_response(unavailable.status_code, unavailable.code, unavailable.message)


def register_redis_error_handler(app: FastAPI) -> None:
    """Connect the Redis error handler to the app."""
    app.add_exception_handler(RedisError, handle_redis_error)
