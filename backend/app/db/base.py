"""Base class and shared columns for every database table."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, MetaData, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAME_MAX_LENGTH = 120  # for person names (staff and patients)

# Fixed names for keys, indexes and constraints, so migrations can find and change them reliably
NAMING_CONVENTION = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ix": "ix_%(column_0_label)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
}


class Base(DeclarativeBase):
    """Parent class of all tables."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    # Every datetime column is stored with its time zone (Postgres type: timestamptz)
    type_annotation_map = {datetime: DateTime(timezone=True)}


class UUIDPrimaryKeyMixin:
    """Adds a random UUID primary key named id."""

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,  # made in Python, so the id is known before saving
        server_default=func.gen_random_uuid(),  # made by Postgres if a row is inserted with plain SQL
    )


class CreatedAtMixin:
    """Adds created_at, filled in by Postgres when the row is inserted."""

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class TimestampMixin(CreatedAtMixin):
    """Adds created_at and updated_at; updated_at changes on every ORM update."""

    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
