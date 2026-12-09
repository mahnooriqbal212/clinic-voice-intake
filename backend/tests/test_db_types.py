"""Tests for the encrypted column types."""

from datetime import date

import pytest
from sqlalchemy.dialects import postgresql

from app.db.types import EncryptedDate, EncryptedJSON, EncryptedText, EncryptedValue
from app.security.encryption import decrypt_text

POSTGRES = postgresql.dialect()
PHONE = "0300-1234567"  # synthetic
BIRTH_DATE = date(1990, 5, 14)  # synthetic


def save_then_load(column_type: EncryptedValue, value):
    """Do what SQLAlchemy does: convert on save, then convert the stored value back on load."""
    stored = column_type.process_bind_param(value, POSTGRES)
    return stored, column_type.process_result_value(stored, POSTGRES)


@pytest.mark.parametrize(
    ("column_type", "value"),
    [
        (EncryptedText(), PHONE),
        (EncryptedText(), "سر میں درد ہے"),
        (EncryptedDate(), BIRTH_DATE),
        (EncryptedJSON(), [{"role": "patient", "text": "سر میں درد ہے"}]),
        (EncryptedJSON(), {"chief_complaint": "Headache", "medicines": ["Panadol"]}),
    ],
)
def test_value_comes_back_unchanged(column_type, value):
    _, loaded = save_then_load(column_type, value)
    assert loaded == value
    assert type(loaded) is type(value)


def test_stored_text_is_encrypted():
    stored, _ = save_then_load(EncryptedText(), PHONE)
    assert PHONE not in stored
    assert decrypt_text(stored) == PHONE


def test_date_is_stored_as_encrypted_iso_text():
    stored, _ = save_then_load(EncryptedDate(), BIRTH_DATE)
    assert "1990" not in stored
    assert decrypt_text(stored) == "1990-05-14"


@pytest.mark.parametrize("column_type", [EncryptedText(), EncryptedDate(), EncryptedJSON()])
def test_empty_value_stays_empty(column_type):
    assert save_then_load(column_type, None) == (None, None)


def test_column_is_postgres_text():
    assert str(EncryptedText().compile(dialect=POSTGRES)) == "TEXT"


def test_json_is_encrypted_as_a_whole():
    stored, _ = save_then_load(EncryptedJSON(), {"chief_complaint": "Headache"})
    assert "Headache" not in stored and "chief_complaint" not in stored


@pytest.mark.parametrize("column_type", EncryptedValue.__subclasses__())
def test_every_encrypted_type_allows_query_caching(column_type):
    # SQLAlchemy reads cache_ok from the class itself, not from its parent
    assert column_type.__dict__.get("cache_ok") is True
