"""Encrypt and decrypt sensitive text with Fernet (AES encryption plus a tamper check)."""

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


class DecryptionError(Exception):
    """Stored text could not be decrypted: the key is wrong or the text was changed."""


@lru_cache
def get_fernet() -> Fernet:
    """Build the Fernet object from ENCRYPTION_KEY once, then reuse it."""
    return Fernet(get_settings().encryption_key.get_secret_value())


def encrypt_text(plain_text: str) -> str:
    """Turn readable text into encrypted text that is safe to store."""
    return get_fernet().encrypt(plain_text.encode()).decode()


def decrypt_text(encrypted_text: str) -> str:
    """Turn stored encrypted text back into readable text."""
    try:
        return get_fernet().decrypt(encrypted_text.encode()).decode()
    except InvalidToken as error:
        raise DecryptionError("Stored data could not be decrypted") from error
