"""Async connection to PostgreSQL and one database session per request."""

from collections.abc import AsyncGenerator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import AppEnv, get_settings

POOL_SIZE = 5  # connections kept open and reused
POOL_MAX_OVERFLOW = 5  # extra connections allowed when the app is busy
POOL_WAIT_SECONDS = 10  # how long a request waits for a free connection
CONNECT_TIMEOUT_SECONDS = 5  # how long to wait for Postgres to answer a new connection


@lru_cache
def get_engine() -> AsyncEngine:
    """Create the connection pool once and reuse it for the whole app."""
    settings = get_settings()
    return create_async_engine(
        settings.database_url.get_secret_value(),
        echo=settings.app_env is AppEnv.DEVELOPMENT,  # print each SQL query while developing
        hide_parameters=True,  # never print the values sent with a query (patient data)
        pool_pre_ping=True,  # test a connection before use, replace it if Postgres dropped it
        pool_size=POOL_SIZE,
        max_overflow=POOL_MAX_OVERFLOW,
        pool_timeout=POOL_WAIT_SECONDS,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )


@lru_cache
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Build the factory that makes new sessions on the shared engine."""
    # expire_on_commit=False keeps loaded values readable after commit without another query
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: open a session for one request and always close it afterwards."""
    async with get_session_factory()() as session:
        yield session


DbSession = Annotated[AsyncSession, Depends(get_db)]  # write `db: DbSession` in an endpoint to get a session


async def close_engine() -> None:
    """Close every pooled connection when the app shuts down."""
    if get_engine.cache_info().currsize:
        await get_engine().dispose()
