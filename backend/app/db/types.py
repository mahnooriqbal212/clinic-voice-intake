"""Custom column types that encrypt values on save and decrypt them on load.

Encrypted columns are saved and read like normal columns, but Postgres holds only scrambled text, and the
same value encrypts differently every time. So an encrypted column must never be used to filter, sort or
group (where, ==, like, in_, order_by, group_by, distinct). Such a query runs without any error but returns
empty or wrongly ordered results. Filter and sort on readable columns instead, such as patients.full_name.

Checking whether a value is empty (column.is_(None)) is fine, because an empty value is stored as plain NULL.
To find every encrypted column, search the models for EncryptedText and EncryptedDate.
"""

from datetime import date
from typing import Any

from sqlalchemy import Dialect, Text
from sqlalchemy.types import TypeDecorator

from app.security.encryption import decrypt_text, encrypt_text


class EncryptedValue[T](TypeDecorator[T]):
    """Stores a value as encrypted text. Subclasses only say how to turn their value into text and back.

    Never filter, sort or group on a column of this type: see the module docstring.
    """

    impl = Text  # encrypted text is longer than the original, so use Postgres TEXT (no length limit)
    cache_ok = True  # no per-column settings, so SQLAlchemy may reuse compiled queries safely

    def to_text(self, value: T) -> str:
        raise NotImplementedError

    def from_text(self, text: str) -> T:
        raise NotImplementedError

    def process_bind_param(self, value: T | None, dialect: Dialect) -> str | None:
        """Runs on save: Python value -> text -> encrypted text."""
        return None if value is None else encrypt_text(self.to_text(value))

    def process_result_value(self, value: Any | None, dialect: Dialect) -> T | None:
        """Runs on load: encrypted text -> text -> Python value."""
        return None if value is None else self.from_text(decrypt_text(value))


class EncryptedText(EncryptedValue[str]):
    """Encrypted column for text, such as a phone number or a transcript."""

    def to_text(self, value: str) -> str:
        return value

    def from_text(self, text: str) -> str:
        return text


class EncryptedDate(EncryptedValue[date]):
    """Encrypted column for a date, stored as ISO text (2001-03-25) before encryption."""

    def to_text(self, value: date) -> str:
        return value.isoformat()

    def from_text(self, text: str) -> date:
        return date.fromisoformat(text)
