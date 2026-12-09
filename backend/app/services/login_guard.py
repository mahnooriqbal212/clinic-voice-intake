"""Login protection on Redis: a per-email lock after repeated failures, and a per-IP attempt limit.

Keys (emails are stored only as a SHA-256 fingerprint, never as plain text):
  auth:login-failures:<email fingerprint>  failed logins in the current window   TTL: LOGIN_WINDOW_MINUTES
  auth:login-lock:<email fingerprint>      present while the email is locked      TTL: LOGIN_LOCK_MINUTES
  auth:login-ip:<ip address>               login attempts from one IP address     TTL: LOGIN_WINDOW_MINUTES

Failures are counted for unknown emails too, so a lock never reveals whether an email has an account.
"""

import hashlib
from collections.abc import Sequence

from redis.asyncio import Redis

from app.config import get_settings
from app.db.models.user import clean_email
from app.security.rate_limit import RateLimit, count_hit, enforce_limit, too_many_requests

FAILURES_PREFIX = "auth:login-failures:"
LOCK_PREFIX = "auth:login-lock:"
IP_PREFIX = "auth:login-ip:"
SECONDS_PER_MINUTE = 60


def email_fingerprint(email: str) -> str:
    """A SHA-256 fingerprint of the cleaned email: the same email always gives the same key."""
    return hashlib.sha256(clean_email(email).encode()).hexdigest()


def failures_key(email: str) -> str:
    return f"{FAILURES_PREFIX}{email_fingerprint(email)}"


def lock_key(email: str) -> str:
    return f"{LOCK_PREFIX}{email_fingerprint(email)}"


def window_seconds() -> int:
    return get_settings().login_window_minutes * SECONDS_PER_MINUTE


async def ensure_ip_allowed(redis: Redis, ip: str) -> None:
    """Count this login attempt for the IP address; 429 once it passes LOGIN_IP_MAX_ATTEMPTS in the window."""
    limit = RateLimit(get_settings().login_ip_max_attempts, window_seconds())
    await enforce_limit(redis, f"{IP_PREFIX}{ip}", limit)


async def ensure_email_not_locked(redis: Redis, email: str) -> None:
    """Refuse with 429 (and Retry-After) while the email is locked. Checked before the password."""
    seconds_left = await redis.ttl(lock_key(email))
    if seconds_left > 0:
        raise too_many_requests(seconds_left)


async def record_failure(redis: Redis, email: str) -> bool:
    """Count one failed login for the email. Return True only when this failure starts a new lock.

    On reaching LOGIN_MAX_FAILURES the lock key is set (NX: only if not already locked) and the failure counter
    is cleared, so counting starts fresh after the lock ends.
    """
    settings = get_settings()
    if await count_hit(redis, failures_key(email), window_seconds()) < settings.login_max_failures:
        return False
    lock_seconds = settings.login_lock_minutes * SECONDS_PER_MINUTE
    started = await redis.set(lock_key(email), "1", ex=lock_seconds, nx=True)
    await redis.delete(failures_key(email))
    return bool(started)


async def clear_failures(redis: Redis, email: str) -> None:
    """Forget earlier failures after a successful login."""
    await redis.delete(failures_key(email))


async def clear_lock(redis: Redis, email: str) -> None:
    """End a lock early and forget earlier failures (admin unlock or password reset). One DEL for both keys."""
    await redis.delete(lock_key(email), failures_key(email))


async def lock_seconds_left(redis: Redis, emails: Sequence[str]) -> list[int]:
    """How many seconds each email stays locked (0 when not locked), read in one round trip.

    TTL answers -2 for a missing key, so anything below zero means "not locked".
    """
    async with redis.pipeline(transaction=False) as pipe:
        for email in emails:
            pipe.ttl(lock_key(email))
        answers = await pipe.execute()
    return [max(seconds, 0) for seconds in answers]
