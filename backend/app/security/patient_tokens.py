"""Tokens for patient intake links. The patient gets the token in a link; the database keeps only its hash."""

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import NamedTuple

from app.config import get_settings

TOKEN_BYTES = 32  # 256 random bits: impossible to guess


class IntakeToken(NamedTuple):
    """A new token (goes into the patient's link) and its hash (goes into the database)."""

    token: str
    token_hash: str


def hash_token(token: str) -> str:
    """SHA-256 of the token as hex. Fast on purpose: a random token cannot be guessed, unlike a password."""
    return hashlib.sha256(token.encode()).hexdigest()


def new_intake_token() -> IntakeToken:
    """Make a random URL-safe token and its hash."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    return IntakeToken(token=token, token_hash=hash_token(token))


def intake_link_expiry(now: datetime) -> datetime:
    """When a link made now stops working."""
    return now + timedelta(hours=get_settings().intake_link_hours)
