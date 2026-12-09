"""Staff login endpoints: log in, see who is logged in, renew the token, change password, log out.

These endpoints use SignedInUser, so an account with a temporary password can still reach them (it needs them
to choose a new password). Every other endpoint uses CurrentUser, which refuses such an account.
"""

from http import HTTPStatus

from fastapi import APIRouter, Request

from app.db.models import AuditAction, User
from app.db.redis import RedisClient
from app.db.session import DbSession
from app.schemas.auth import ChangePasswordRequest, LoginRequest, TokenResponse
from app.schemas.staff import StaffProfile
from app.security.blocklist import block_token
from app.security.dependencies import SignedInUser, TokenClaimsDep
from app.security.rate_limit import client_ip
from app.security.tokens import IssuedToken, issue_access_token
from app.services.audit import record_staff_action
from app.services.auth import authenticate, change_own_password, ensure_session_still_open

router = APIRouter(prefix="/auth", tags=["auth"])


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
async def read_me(user: SignedInUser) -> StaffProfile:
    """Show who is logged in."""
    return StaffProfile.model_validate(user)


@router.post("/refresh")
async def refresh(user: SignedInUser, claims: TokenClaimsDep) -> TokenResponse:
    """Swap a still-valid token for a fresh one, keeping the original login time.

    Refused once the session is older than SESSION_MAX_HOURS. The new token carries the role the account
    has now, read from the database.
    """
    ensure_session_still_open(claims.auth_time)
    return build_token_response(user, issue_access_token(user.id, user.role, auth_time=claims.auth_time))


@router.post("/change-password")
async def change_password(
    body: ChangePasswordRequest, user: SignedInUser, claims: TokenClaimsDep, db: DbSession, redis: RedisClient
) -> TokenResponse:
    """Replace your own password. Every earlier token stops working; the reply carries a fresh one.

    A wrong current password replies 400 and counts toward the login lock.
    """
    await change_own_password(db, redis, user, body.current_password, body.new_password)
    await db.commit()
    await block_token(redis, claims)
    return build_token_response(user, issue_access_token(user.id, user.role, auth_time=claims.auth_time))


@router.post("/logout", status_code=HTTPStatus.NO_CONTENT)
async def logout(user: SignedInUser, claims: TokenClaimsDep, db: DbSession, redis: RedisClient) -> None:
    """Stop this token at once (blocklist) and record the logout in the audit log."""
    await block_token(redis, claims)
    record_staff_action(db, user, AuditAction.LOGOUT)
    await db.commit()
