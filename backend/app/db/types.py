"""Custom column types: enums stored by value, and encrypted columns.

Encrypted types encrypt values on save and decrypt them on load.

Encrypted columns are saved and read like normal columns, but Postgres holds only scrambled text, and the
same value encrypts differently every time. So an encrypted column must never be used to filter, sort or
group (where, ==, like, in_, order_by, group_by, distinct). Such a query runs without any error but returns
empty or wrongly ordered results. Filter and sort on readable columns instead, such as patients.full_name.

Checking whether a value is empty (column.is_(None)) is fine, because an empty value is stored as plain NULL.
To find every encrypted column, search the models for EncryptedText, EncryptedDate and EncryptedJSON.
"""

import json
from datetime import date
from enum import StrEnum
from typing import Any

from sqlalchemy import Dialect, Enum, Text
from sqlalchemy.types import TypeDecorator

from app.security.encryption import decrypt_text, encrypt_text

ENUM_TEXT_LENGTH = 50  # column width for enums stored as plain text


def db_enum(enum_class: type[StrEnum], name: str, *, native: bool = True) -> Enum:
    """Enum column that stores each member's value ("doctor"), not its Python name ("DOCTOR").

    native=True makes a Postgres ENUM type: the database refuses any other value, but adding a value
    needs a migration. native=False stores plain text, checked only in Python: for lists that grow often.
    """
    return Enum(
        enum_class,
        name=name,
        native_enum=native,
        length=ENUM_TEXT_LENGTH,
        values_callable=lambda members: [member.value for member in members],
    )


class EncryptedValue[T](TypeDecorator[T]):
    """Stores a value as encrypted text. Subclasses only say how to turn their value into text and back.

    Never filter, sort or group on a column of this type: see the module docstring.
    """

    impl = Text  # encrypted text is longer than the original, so use Postgres TEXT (no length limit)
    # No per-column settings, so SQLAlchemy may reuse compiled queries safely. SQLAlchemy reads this flag
    # from each class's own body only, so every subclass repeats it
    cache_ok = True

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

    cache_ok = True

    def to_text(self, value: str) -> str:
        return value

    def from_text(self, text: str) -> str:
        return text


class EncryptedDate(EncryptedValue[date]):
    """Encrypted column for a date, stored as ISO text (2001-03-25) before encryption."""

    cache_ok = True

    def to_text(self, value: date) -> str:
        return value.isoformat()

    def from_text(self, text: str) -> date:
        return date.fromisoformat(text)


type JSONValue = dict[str, Any] | list[Any]


class EncryptedJSON(EncryptedValue[JSONValue]):
    """Encrypted column for structured data (a dict or list), stored as JSON text before encryption.

    Changes made inside a loaded dict or list are not noticed by SQLAlchemy: assign a new value
    (session_row.transcript = [*old_turns, new_turn]) so the change is saved.
    """

    cache_ok = True

    def to_text(self, value: JSONValue) -> str:
        return json.dumps(value, ensure_ascii=False)  # keep Urdu letters readable inside the JSON

    def from_text(self, text: str) -> JSONValue:
        return json.loads(text)
