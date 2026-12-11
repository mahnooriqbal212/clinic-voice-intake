"""A small fixed-window rate limiter on Redis, reusable by any endpoint.

Key:   <area>:<purpose>:<who>, for example auth:login-ip:203.0.113.7
Value: a counter of hits in the current window
TTL:   the window length. The counter is created with the TTL on the first hit, and Redis deletes it when the
       window ends, so counting starts again from zero.

Like a turnstile that lets 50 people through per quarter hour and resets its counter every quarter hour.
"""

from dataclasses import dataclass

from fastapi import Request
from redis.asyncio import Redis

from app.errors import TooManyRequestsError

UNKNOWN_CLIENT = "unknown"


def client_ip(request: Request) -> str:
    """The caller's IP address, used as the "who" in per-IP limits.

    Behind a hosting proxy, TrustedProxyClientMiddleware has already replaced request.client with the address
    the proxy wrote (TRUSTED_PROXY_COUNT), so a caller cannot fake it by sending X-Forwarded-For themselves.
    """
    return request.client.host if request.client else UNKNOWN_CLIENT


@dataclass(frozen=True, slots=True)
class RateLimit:
    """At most max_hits within window_seconds."""

    max_hits: int
    window_seconds: int


async def count_hit(redis: Redis, key: str, window_seconds: int) -> int:
    """Add one hit and return the count in the current window.

    Both commands run together in one MULTI transaction, so a counter can never exist without its TTL:
      SET key 0 EX window NX  -> create the counter with its timer, only if it does not exist yet
      INCR key                -> add one and return the new count
    """
    async with redis.pipeline(transaction=True) as pipe:
        pipe.set(key, 0, ex=window_seconds, nx=True)
        pipe.incr(key)
        _created, count = await pipe.execute()
    return count


async def seconds_until_reset(redis: Redis, key: str) -> int:
    """Seconds until the key disappears (at least 1, so a client never retries at once)."""
    return max(await redis.ttl(key), 1)


def too_many_requests(retry_after_seconds: int) -> TooManyRequestsError:
    """A 429 error carrying the Retry-After header: how many seconds the client should wait."""
    return TooManyRequestsError(headers={"Retry-After": str(retry_after_seconds)})


async def enforce_limit(redis: Redis, key: str, limit: RateLimit) -> None:
    """Count this hit; raise a 429 with Retry-After once the limit is passed."""
    if await count_hit(redis, key, limit.window_seconds) > limit.max_hits:
        raise too_many_requests(await seconds_until_reset(redis, key))
