"""Staff login tokens (JWT, signed with HS256).

A token is a signed note: "user X, role Y, valid until Z". The signature proves this server wrote it, so it
cannot be edited without the server noticing. It is signed, not encrypted: anyone holding it can read the
claims, so it never carries anything secret or medical.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

import jwt

from app.config import get_settings
from app.db.models.user import User, UserRole
from app.errors import UnauthorizedError

JWT_ALGORITHM = "HS256"
# Decoding refuses a token that lacks any of these
REQUIRED_CLAIMS = ("sub", "role", "iat", "exp", "jti", "auth_time", "ver")


@dataclass(frozen=True, slots=True)
class TokenClaims:
    """What a valid token says, already turned into Python types."""

    user_id: uuid.UUID
    role: UserRole
    issued_at: datetime
    expires_at: datetime
    token_id: str  # the jti: a random id for this one token, so it can be revoked on its own
    auth_time: datetime  # when the person typed their password; renewals keep it
    token_version: int  # the account's token_version when the token was made


def to_timestamp(moment: datetime) -> int:
    """Seconds since 1970 (UTC), the time format JWT uses."""
    return int(moment.timestamp())


def from_timestamp(seconds: int) -> datetime:
    """Turn a JWT time back into a UTC datetime."""
    return datetime.fromtimestamp(seconds, UTC)


class IssuedToken(NamedTuple):
    """A new token and the moment it stops working (sent to the client so it knows when to renew)."""

    token: str
    expires_at: datetime


def get_signing_key() -> str:
    """The secret that signs and checks every token."""
    return get_settings().jwt_secret.get_secret_value()


def token_expiry(now: datetime) -> datetime:
    """When a token made now stops working."""
    return now + timedelta(minutes=get_settings().jwt_expire_minutes)


def build_claims(
    user_id: uuid.UUID, role: UserRole, now: datetime, auth_time: datetime, token_version: int = 0
) -> dict[str, Any]:
    """The token's contents: who, which role, when it was made, when it dies, its own id, the login time,
    and the account's token version."""
    return {
        "sub": str(user_id),
        "role": role.value,
        "iat": to_timestamp(now),
        "exp": to_timestamp(token_expiry(now)),
        "jti": uuid.uuid4().hex,
        "auth_time": to_timestamp(auth_time),
        "ver": token_version,
    }


def create_access_token(
    user_id: uuid.UUID,
    role: UserRole,
    now: datetime | None = None,
    auth_time: datetime | None = None,
    token_version: int = 0,
) -> str:
    """Make a signed token. A fresh login leaves auth_time empty; a renewal passes the original login time."""
    now = now or datetime.now(UTC)
    claims = build_claims(user_id, role, now, auth_time or now, token_version)
    return jwt.encode(claims, get_signing_key(), algorithm=JWT_ALGORITHM)


def issue_access_token(user: User, auth_time: datetime | None = None) -> IssuedToken:
    """Make a token for this account now and report when it expires.

    It carries the account's current role and token version. Whole seconds, so expires_at matches the token.
    """
    now = datetime.now(UTC).replace(microsecond=0)
    token = create_access_token(user.id, user.role, now, auth_time, user.token_version)
    return IssuedToken(token, token_expiry(now))


def read_version(value: Any) -> int:
    """The token's version claim. Only a whole number is accepted (not true/false, text or a fraction)."""
    if type(value) is not int:
        raise TypeError("token version must be an integer")
    return value


def to_token_claims(payload: dict[str, Any]) -> TokenClaims:
    """Turn checked token contents into TokenClaims. Raises ValueError or TypeError on a malformed value."""
    return TokenClaims(
        user_id=uuid.UUID(payload["sub"]),
        role=UserRole(payload["role"]),
        issued_at=from_timestamp(payload["iat"]),
        expires_at=from_timestamp(payload["exp"]),
        token_id=str(payload["jti"]),
        auth_time=from_timestamp(payload["auth_time"]),
        token_version=read_version(payload["ver"]),
    )


def decode_access_token(token: str) -> TokenClaims:
    """Check a token's signature, expiry and claims, and return what it says.

    Only HS256 is accepted, so a token claiming another algorithm (or "none") is refused. Every failure gives
    the same UnauthorizedError, so the reply never tells an attacker which check failed.
    """
    try:
        payload = jwt.decode(
            token, get_signing_key(), algorithms=[JWT_ALGORITHM], options={"require": list(REQUIRED_CLAIMS)}
        )
        return to_token_claims(payload)
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise UnauthorizedError() from None
