"""The logout blocklist: tokens that were logged out before they expired.

Key:   auth:blocklist:<jti>   (the token's own random id)
Value: "1"                    (only the key's existence matters)
TTL:   the time the token has left to live. When the token would have expired anyway, Redis deletes the
       key by itself, so the list never grows forever.
"""

from datetime import UTC, datetime

from redis.asyncio import Redis

from app.security.tokens import TokenClaims

BLOCKLIST_PREFIX = "auth:blocklist:"


def blocklist_key(token_id: str) -> str:
    """The Redis key that marks one token as logged out."""
    return f"{BLOCKLIST_PREFIX}{token_id}"


def seconds_left(claims: TokenClaims, now: datetime | None = None) -> int:
    """How many whole seconds the token still has before it expires (0 if already expired)."""
    now = now or datetime.now(UTC)
    return max(int((claims.expires_at - now).total_seconds()), 0)


async def block_token(redis: Redis, claims: TokenClaims, now: datetime | None = None) -> None:
    """Stop a token from working, for the rest of its life. An already-expired token needs no entry."""
    ttl = seconds_left(claims, now)
    if ttl > 0:
        await redis.set(blocklist_key(claims.token_id), "1", ex=ttl)


async def is_token_blocked(redis: Redis, token_id: str) -> bool:
    """True if this token was logged out."""
    return await redis.exists(blocklist_key(token_id)) == 1
