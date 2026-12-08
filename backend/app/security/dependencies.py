"""FastAPI dependencies that decide who is calling and what they may reach.

Usage on an endpoint:
    @router.get("/appointments")
    async def list_appointments(user: Annotated[User, Depends(require_role(UserRole.RECEPTIONIST))]): ...
"""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.db.models import User, UserRole
from app.db.redis import RedisClient
from app.db.session import DbSession
from app.errors import ForbiddenError, UnauthorizedError
from app.security.blocklist import is_token_blocked
from app.security.tokens import TokenClaims, decode_access_token

# auto_error=False: a missing header reaches our own 401 in the standard error shape
bearer_scheme = HTTPBearer(auto_error=False, description="Paste the access_token returned by POST /auth/login.")


async def get_token_claims(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    redis: RedisClient,
) -> TokenClaims:
    """Read and check the Bearer token. A missing, invalid, expired or logged-out token gives a 401.

    If Redis cannot be reached, the blocklist check raises and the request gets a 503 (fail closed).
    """
    if credentials is None:
        raise UnauthorizedError()
    claims = decode_access_token(credentials.credentials)
    if await is_token_blocked(redis, claims.token_id):
        raise UnauthorizedError()
    return claims


TokenClaimsDep = Annotated[TokenClaims, Depends(get_token_claims)]


async def get_current_user(claims: TokenClaimsDep, db: DbSession) -> User:
    """Return the logged-in staff member, loaded fresh from the database on every request.

    Loading the row each time means a disabled account or a changed role takes effect on the very next request.
    An unknown user and a disabled account give the same 401 as a bad token.
    """
    user = await db.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(*roles: UserRole) -> Callable[[User], Awaitable[User]]:
    """Build a dependency that lets in only the given roles and returns the user.

    The role comes from the database row, never from the token, so it is always the current one.
    """
    allowed = frozenset(roles)
    if not allowed:
        raise ValueError("require_role needs at least one role")

    async def check_role(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise ForbiddenError()
        return user

    return check_role
