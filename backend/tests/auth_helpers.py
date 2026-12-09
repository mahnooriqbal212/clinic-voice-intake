"""Small helpers that build login headers (staff) and link headers (patients) for HTTP tests."""

from app.db.models import User
from app.security.patient_access import INTAKE_TOKEN_HEADER
from app.security.tokens import create_access_token


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def token_for(user: User) -> dict[str, str]:
    """Headers with a fresh, valid token for this staff member (current role and token version)."""
    return bearer(create_access_token(user.id, user.role, token_version=user.token_version))


def intake_header(token: str) -> dict[str, str]:
    """Headers a patient's page sends: the token from their intake link."""
    return {INTAKE_TOKEN_HEADER: token}
