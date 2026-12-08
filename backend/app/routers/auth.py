"""Staff login endpoints: log in, see who is logged in, renew the token, log out."""

import uuid
from datetime import datetime
from http import HTTPStatus
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from app.db.models import AuditAction, User, UserRole
from app.db.models.user import EMAIL_MAX_LENGTH
from app.db.redis import RedisClient
from app.db.session import DbSession
from app.security.blocklist import block_token
from app.security.dependencies import CurrentUser, TokenClaimsDep
from app.security.passwords import PASSWORD_MAX_LENGTH
from app.security.rate_limit import client_ip
from app.security.tokens import IssuedToken, issue_access_token
from app.services.audit import record_staff_action
from app.services.auth import authenticate, ensure_session_still_open

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    """What the login form sends. Length limits stop oversized input before any work is done."""

    email: str = Field(min_length=3, max_length=EMAIL_MAX_LENGTH)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class StaffProfile(BaseModel):
    """The safe public view of a staff account (never the password hash)."""

    model_config = ConfigDict(from_attributes=True)  # can be built straight from a User row

    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole


class TokenResponse(BaseModel):
    """A new token, when it expires, and who it belongs to."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime  # the client renews shortly before this moment
    user: StaffProfile


def build_token_response(user: User, issued: IssuedToken) -> TokenResponse:
    """Pack a newly issued token and the user's profile into one reply."""
    return TokenResponse(
        access_token=issued.token, expires_at=issued.expires_at, user=StaffProfile.model_validate(user)
    )


@router.post("/login")
async def login(body: LoginRequest, request: Request, db: DbSession, redis: RedisClient) -> TokenResponse:
    """Log in with email and password. Any failure replies "Email or password is incorrect." (401).

    Too many attempts from one IP address, or a locked email, reply 429 with a Retry-After header.
    """
    user = await authenticate(db, redis, body.email, body.password, client_ip(request))
    return build_token_response(user, issue_access_token(user.id, user.role))


@router.get("/me")
async def read_me(user: CurrentUser) -> StaffProfile:
    """Show who is logged in."""
    return StaffProfile.model_validate(user)


@router.post("/refresh")
async def refresh(user: CurrentUser, claims: TokenClaimsDep) -> TokenResponse:
    """Swap a still-valid token for a fresh one, keeping the original login time.

    Refused once the session is older than SESSION_MAX_HOURS. The new token carries the role the account
    has now, read from the database.
    """
    ensure_session_still_open(claims.auth_time)
    return build_token_response(user, issue_access_token(user.id, user.role, auth_time=claims.auth_time))


@router.post("/logout", status_code=HTTPStatus.NO_CONTENT)
async def logout(user: CurrentUser, claims: TokenClaimsDep, db: DbSession, redis: RedisClient) -> None:
    """Stop this token at once (blocklist) and record the logout in the audit log."""
    await block_token(redis, claims)
    record_staff_action(db, user, AuditAction.LOGOUT)
    await db.commit()
