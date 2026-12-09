"""Password hashing with argon2id.

A hash is one-way: the password cannot be recovered from it. At login the typed password is hashed again
and compared. Each hash has its own random salt, so the same password never gives the same hash twice.
"""

import secrets
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# Longer input is refused before hashing, so nobody can keep the server busy hashing huge "passwords"
PASSWORD_MAX_LENGTH = 128
# The shortest password a person may choose for their own account
MIN_PASSWORD_LENGTH = 12
# 12 random bytes = 96 bits, written as 16 URL-safe characters
TEMPORARY_PASSWORD_BYTES = 12


@lru_cache
def get_password_hasher() -> PasswordHasher:
    """Return one shared hasher using argon2-cffi's defaults (argon2id, 64 MiB memory, 3 passes, RFC 9106)."""
    return PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a password for storing. The result holds the algorithm, settings, salt and hash in one string."""
    return get_password_hasher().hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Return True only if the password matches the stored hash.

    A wrong password and a damaged or unreadable stored hash both return False, so login fails closed.
    """
    try:
        return get_password_hasher().verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Return True if the hash was made with older, weaker settings and should be replaced at the next login."""
    return get_password_hasher().check_needs_rehash(password_hash)


@lru_cache
def get_dummy_hash() -> str:
    """A hash of a random password nobody knows, made once and reused."""
    return hash_password(secrets.token_urlsafe(32))


def verify_dummy_password(password: str) -> None:
    """Spend the same time as a real check when no account matches the email.

    Without this, a login with an unknown email would answer faster than one with a known email,
    and the reply time alone would reveal which emails have accounts.
    """
    verify_password(password, get_dummy_hash())


def new_temporary_password() -> str:
    """A random one-time password for a new or reset account; the person must replace it at first login."""
    return secrets.token_urlsafe(TEMPORARY_PASSWORD_BYTES)
