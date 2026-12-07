"""Tests for encrypting and decrypting sensitive text."""

import base64

import pytest
from cryptography.fernet import Fernet

from app.config import get_settings
from app.security.encryption import DecryptionError, decrypt_text, encrypt_text, get_fernet

PHONE = "0300-1234567"  # synthetic
URDU_TEXT = "سر میں درد ہے"  # "I have a headache"


def use_new_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switch to a different encryption key, as if the server had another key."""
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    get_fernet.cache_clear()


@pytest.mark.parametrize("plain_text", [PHONE, URDU_TEXT, ""])
def test_decrypt_gives_back_the_original_text(plain_text):
    assert decrypt_text(encrypt_text(plain_text)) == plain_text


def test_encrypted_text_hides_the_original():
    assert PHONE not in encrypt_text(PHONE)


def test_same_text_encrypts_differently_each_time():
    assert encrypt_text(PHONE) != encrypt_text(PHONE)


def test_wrong_key_cannot_decrypt(monkeypatch):
    stored = encrypt_text(PHONE)
    use_new_key(monkeypatch)
    with pytest.raises(DecryptionError):
        decrypt_text(stored)


def test_changed_text_is_detected():
    raw = bytearray(base64.urlsafe_b64decode(encrypt_text(PHONE)))
    raw[-1] ^= 1  # flip one bit of the stored bytes
    tampered = base64.urlsafe_b64encode(raw).decode()
    with pytest.raises(DecryptionError):
        decrypt_text(tampered)


def test_decryption_error_never_shows_the_data(monkeypatch):
    stored = encrypt_text(PHONE)
    use_new_key(monkeypatch)
    with pytest.raises(DecryptionError) as error:
        decrypt_text(stored)
    assert PHONE not in str(error.value)
    assert stored not in str(error.value)
