"""Shared test setup. Tests run with fake settings only, never the real environment values.

Database tests use TEST_DATABASE_URL (a separate clinic_test database). Each test runs inside a
transaction that is rolled back at the end, so tests never see each other's data.
"""

import asyncio
import os
from collections.abc import AsyncGenerator

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import app.db.models  # noqa: F401  (registers every table and trigger)
from app.config import Settings, get_settings
from app.db.base import Base
from app.security.encryption import get_fernet

FAKE_ENV = {
    "APP_ENV": "development",
    "FRONTEND_ORIGIN": "http://frontend.test",
    "JWT_SECRET": "fake-jwt-secret-for-tests-0123456789abcdef",
    "JWT_EXPIRE_MINUTES": "15",
    "ENCRYPTION_KEY": Fernet.generate_key().decode(),  # new random key each test run
    "DATABASE_URL": "postgresql+psycopg://fake:fake@db.test:5432/fake",
    "REDIS_URL": "redis://:fake@redis.test:6379/0",
}

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")  # not an app setting, so it survives the cleanup
TEST_DATABASE_SUFFIX = "_test"  # the schema is wiped on every run, so only a *_test database is allowed


def use_only_fake_settings() -> None:
    """Remove every real app setting from this test process, then add the fake ones."""
    for field_name in Settings.model_fields:
        os.environ.pop(field_name.upper(), None)
    os.environ.update(FAKE_ENV)


# Runs before any test imports app.main, so the app is built with fake settings
use_only_fake_settings()


@pytest.fixture(autouse=True)
def fresh_settings():
    """Make every test read the settings again, so changes in one test never leak into another."""
    get_settings.cache_clear()
    get_fernet.cache_clear()
    yield
    get_settings.cache_clear()
    get_fernet.cache_clear()


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests on asyncio, the same event loop the app uses."""
    return "asyncio"


async def create_database_if_missing(url: str) -> None:
    """Create the test database by connecting to Postgres's built-in 'postgres' database."""
    database_name = make_url(url).database
    admin_engine = create_async_engine(
        make_url(url).set(database="postgres"), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
    async with admin_engine.connect() as conn:
        found = await conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": database_name})
        if not found:
            await conn.execute(text(f'CREATE DATABASE "{database_name}"'))
    await admin_engine.dispose()


async def rebuild_schema(url: str) -> None:
    """Drop everything in the test database and create every table, rule and trigger again."""
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """Prepare the test database once per test run. Database tests are skipped if it is not configured."""
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set")
    if not make_url(TEST_DATABASE_URL).database.endswith(TEST_DATABASE_SUFFIX):
        pytest.exit(f"Refusing to use a database whose name does not end in '{TEST_DATABASE_SUFFIX}'")
    asyncio.run(create_database_if_missing(TEST_DATABASE_URL))
    asyncio.run(rebuild_schema(TEST_DATABASE_URL))
    return TEST_DATABASE_URL


@pytest.fixture
async def db(test_database_url: str) -> AsyncGenerator[AsyncSession, None]:
    """A database session inside a transaction that is always rolled back after the test."""
    engine = create_async_engine(test_database_url, poolclass=NullPool)
    async with engine.connect() as conn:
        outer = await conn.begin()
        # create_savepoint: a commit inside the test only ends a savepoint, never the outer transaction
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
        try:
            yield session
        finally:
            await session.close()
            await outer.rollback()
    await engine.dispose()
