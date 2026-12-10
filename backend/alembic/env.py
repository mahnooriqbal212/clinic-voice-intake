"""Alembic environment: connects to the database and compares it with the models for autogenerate."""

import asyncio
from logging.config import fileConfig
from typing import Any

from alembic import context
from alembic.autogenerate.api import AutogenContext
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import app.db.models  # noqa: F401  (registers every table on Base.metadata)
from app.config import get_settings
from app.db.base import Base
from app.db.types import EncryptedValue

config = context.config
target_metadata = Base.metadata

# The migration tests turn this off, so Alembic does not replace pytest's logging setup
if config.config_file_name is not None and config.attributes.get("configure_logging", True):
    fileConfig(config.config_file_name)


def get_database_url() -> str:
    """Use the URL a caller passed in (the migration tests), otherwise DATABASE_URL from the settings."""
    return config.attributes.get("database_url") or get_settings().database_url.get_secret_value()


def render_item(type_: str, obj: Any, _autogen_context: AutogenContext) -> str | bool:
    """Write encrypted columns into migrations as plain TEXT, so a migration never imports app code."""
    if type_ == "type" and isinstance(obj, EncryptedValue):
        return "sa.Text()"
    return False  # everything else: Alembic's normal rendering


def run_migrations_offline() -> None:
    """Print the SQL instead of running it (alembic upgrade head --sql)."""
    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        render_item=render_item,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run the migrations on an open connection, all inside one transaction."""
    # One transaction per migration: a new enum value (ALTER TYPE ... ADD VALUE) is committed before a later
    # migration uses it. Postgres refuses to use a value added in the same, still open, transaction.
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_item=render_item,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Open one connection (no pool: Alembic runs once and exits) and run the migrations on it."""
    engine = create_async_engine(get_database_url(), poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


def run_migrations_online() -> None:
    """Connect to the database and run the migrations."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
