"""Tests for the encrypted column types."""

from datetime import date

import pytest
from sqlalchemy.dialects import postgresql

from app.db.types import EncryptedDate, EncryptedText, EncryptedValue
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
    [(EncryptedText(), PHONE), (EncryptedText(), "سر میں درد ہے"), (EncryptedDate(), BIRTH_DATE)],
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


@pytest.mark.parametrize("column_type", [EncryptedText(), EncryptedDate()])
def test_empty_value_stays_empty(column_type):
    assert save_then_load(column_type, None) == (None, None)


def test_column_is_postgres_text():
    assert str(EncryptedText().compile(dialect=POSTGRES)) == "TEXT"
