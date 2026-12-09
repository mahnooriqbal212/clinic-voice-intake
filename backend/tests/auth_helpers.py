"""Small helpers that build Authorization headers for HTTP tests."""

from app.db.models import User
from app.security.tokens import create_access_token


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def token_for(user: User) -> dict[str, str]:
    """Headers with a fresh, valid token for this staff member (current role and token version)."""
    return bearer(create_access_token(user.id, user.role, token_version=user.token_version))
