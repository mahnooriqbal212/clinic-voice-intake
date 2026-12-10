"""Shared test setup. Tests run with fake settings only, never the real environment values.

Database tests use TEST_DATABASE_URL (a separate clinic_test database). Each test runs inside a
transaction that is rolled back at the end, so tests never see each other's data.
Redis tests use TEST_REDIS_URL (Redis database 15), which is emptied before and after every test.
"""

import asyncio
import os
from collections.abc import AsyncGenerator
from urllib.parse import urlparse

import httpx2
import pytest
from cryptography.fernet import Fernet
from redis.asyncio import Redis
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import app.db.models  # noqa: F401  (registers every table and trigger)
from app.agent.llm import get_chat_model
from app.config import Settings, get_settings
from app.db.base import Base
from app.security.encryption import get_fernet
from app.services.speech import get_transcriber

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
TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL")
TEST_REDIS_DATABASE = "/15"  # Redis is emptied in every test, so only database 15 is allowed (the app uses 0)
# The live Pinecone test is opt-in: only then is the real key kept aside, before the cleanup below removes it
RUN_LIVE_PINECONE = os.environ.get("RUN_LIVE_PINECONE") == "1"
LIVE_PINECONE_API_KEY = os.environ.get("PINECONE_API_KEY") if RUN_LIVE_PINECONE else None
# The live model and speech tests are opt-in too: only then are the real Groq and OpenAI keys kept aside
RUN_LIVE_LLM = os.environ.get("RUN_LIVE_LLM") == "1"
RUN_LIVE_VOICE = os.environ.get("RUN_LIVE_VOICE") == "1"
LIVE_LLM_KEYS = (
    {name: os.environ.get(name) for name in ("GROQ_API_KEY", "OPENAI_API_KEY")} if RUN_LIVE_LLM or RUN_LIVE_VOICE else {}
)


def use_only_fake_settings() -> None:
    """Remove every real app setting from this test process, then add the fake ones."""
    for field_name in Settings.model_fields:
        os.environ.pop(field_name.upper(), None)
    os.environ.update(FAKE_ENV)


# Runs before any test imports app.main, so the app is built with fake settings
use_only_fake_settings()


CACHED_BUILDERS = (get_settings, get_fernet, get_chat_model, get_transcriber)  # each one is built from the settings


@pytest.fixture(autouse=True)
def fresh_settings():
    """Make every test read the settings again, so changes in one test never leak into another."""
    for builder in CACHED_BUILDERS:
        builder.cache_clear()
    yield
    for builder in CACHED_BUILDERS:
        builder.cache_clear()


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


@pytest.fixture
async def redis() -> AsyncGenerator[Redis, None]:
    """A client for the test Redis database, empty at the start and the end of the test."""
    if not TEST_REDIS_URL:
        pytest.skip("TEST_REDIS_URL is not set")
    if urlparse(TEST_REDIS_URL).path != TEST_REDIS_DATABASE:
        pytest.exit(f"Refusing to use a Redis database other than {TEST_REDIS_DATABASE}")
    client = Redis.from_url(TEST_REDIS_URL, decode_responses=True)
    await client.flushdb()
    try:
        yield client
    finally:
        await client.flushdb()
        await client.aclose()


@pytest.fixture
async def app_client(db, redis) -> AsyncGenerator[httpx2.AsyncClient, None]:
    """An HTTP client for the real app, wired to the test database session and the test Redis."""
    from app.db.redis import get_redis
    from app.db.session import get_db
    from app.main import app

    async def use_test_db() -> AsyncGenerator[AsyncSession, None]:
        yield db

    app.dependency_overrides[get_db] = use_test_db
    app.dependency_overrides[get_redis] = lambda: redis
    try:
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test") as http:
            yield http
    finally:
        app.dependency_overrides.clear()
