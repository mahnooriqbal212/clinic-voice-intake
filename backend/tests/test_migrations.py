"""The migrations must build exactly the database that the models and app/db/ddl.py describe.

A separate database is built with "alembic upgrade head" and compared with clinic_test, which is built
with Base.metadata.create_all(). If the frozen trigger SQL in a migration and app/db/ddl.py ever drift
apart, or a model changes without a migration, these tests fail.
"""

import asyncio
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db.base import Base
from tests.conftest import TEST_DATABASE_SUFFIX, create_database_if_missing

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
NOT_EXTENSION_OBJECT = "NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = {oid} AND d.deptype = 'e')"

# Each query lists one kind of database object as plain text, so two databases can be compared as sets
SCHEMA_FACTS_SQL = {
    "tables": "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'",
    "constraints": "SELECT conrelid::regclass || '.' || conname FROM pg_constraint "
    "WHERE connamespace = 'public'::regnamespace AND conrelid::regclass::text <> 'alembic_version'",
    "indexes": "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename <> 'alembic_version'",
    "enum_types": "SELECT typname FROM pg_type WHERE typtype = 'e'",
    "extensions": "SELECT extname FROM pg_extension",
    "triggers": "SELECT tgname || ' ON ' || tgrelid::regclass FROM pg_trigger WHERE NOT tgisinternal",
    "functions": "SELECT p.proname || ': ' || p.prosrc FROM pg_proc p "
    "WHERE p.pronamespace = 'public'::regnamespace AND " + NOT_EXTENSION_OBJECT.format(oid="p.oid"),
}


def migrations_database_url(test_database_url: str) -> str:
    """clinic_test -> clinic_migrations_test (the name still ends in _test)."""
    url = make_url(test_database_url)
    base_name = url.database.removesuffix(TEST_DATABASE_SUFFIX)
    return url.set(database=f"{base_name}_migrations{TEST_DATABASE_SUFFIX}").render_as_string(hide_password=False)


def alembic_config(database_url: str) -> Config:
    """Point Alembic at a given database, without letting it change pytest's logging."""
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = database_url
    config.attributes["configure_logging"] = False
    return config


async def empty_schema(url: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


async def schema_facts(url: str) -> dict[str, set[str]]:
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.connect() as conn:
        facts = {name: set((await conn.scalars(text(sql))).all()) for name, sql in SCHEMA_FACTS_SQL.items()}
    await engine.dispose()
    return facts


async def model_differences(url: str) -> list:
    """What autogenerate would still add or change: empty when the database matches the models."""
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.connect() as conn:
        differences = await conn.run_sync(
            lambda sync_conn: compare_metadata(MigrationContext.configure(sync_conn), Base.metadata)
        )
    await engine.dispose()
    return differences


@pytest.fixture(scope="module")
def migrated_url(test_database_url: str) -> str:
    """A fresh database built only by running every migration."""
    url = migrations_database_url(test_database_url)
    asyncio.run(create_database_if_missing(url))
    asyncio.run(empty_schema(url))
    command.upgrade(alembic_config(url), "head")
    return url


def test_migrated_database_matches_the_models(migrated_url):
    assert asyncio.run(model_differences(migrated_url)) == []


def test_migrations_and_ddl_build_the_same_database(migrated_url, test_database_url):
    from_migrations = asyncio.run(schema_facts(migrated_url))
    from_models = asyncio.run(schema_facts(test_database_url))
    for kind in SCHEMA_FACTS_SQL:
        assert from_migrations[kind] == from_models[kind], kind


def test_downgrade_removes_everything_and_upgrade_rebuilds_it(migrated_url):
    command.downgrade(alembic_config(migrated_url), "base")
    after_downgrade = asyncio.run(schema_facts(migrated_url))
    assert all(not after_downgrade[kind] for kind in SCHEMA_FACTS_SQL if kind != "extensions")
    assert "btree_gist" not in after_downgrade["extensions"]

    command.upgrade(alembic_config(migrated_url), "head")
    assert asyncio.run(model_differences(migrated_url)) == []
