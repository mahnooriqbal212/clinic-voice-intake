"""Tests for loading guidelines into Pinecone, using in-memory fakes instead of the real service."""

import pytest
from pinecone.exceptions import PineconeException
from redis.asyncio import Redis

import app.ingest_guidelines as ingestion
from app.agent.chunking import chunk_document
from app.agent.retriever import CACHE_PREFIX
from app.config import get_settings
from app.db.pinecone import EMBEDDING_DIMENSION, METRIC
from app.ingest_guidelines import IngestPlan, ensure_index, ingest, plan_changes, read_stored_fingerprints, run
from tests.fake_pinecone import FakeGuidelineIndex, FakePineconeControl
from tests.test_redis_client import CLOSED_PORT_URL

pytestmark = pytest.mark.anyio

NAMESPACE = "guidelines-test"
GUIDE = "# Fever\n## Onset\nAsk when it started.\n## Medicines\nAsk what was taken.\n## Contacts\nAsk who else is ill.\n"


def fever_chunks(text: str = GUIDE):
    return chunk_document("fever", text)


async def run_ingest(index: FakeGuidelineIndex, text: str = GUIDE) -> IngestPlan:
    return await ingest(index, index, fever_chunks(text), NAMESPACE)


def test_plan_finds_new_changed_unchanged_and_removed_chunks():
    onset, medicines, contacts = fever_chunks()
    stored = {onset.id: onset.fingerprint, medicines.id: "old-fingerprint", "fever#removed": "x"}
    plan = plan_changes([onset, medicines, contacts], stored)
    assert [chunk.id for chunk in plan.to_upsert] == [medicines.id, contacts.id]
    assert plan.to_delete == ["fever#removed"]
    assert plan.unchanged == 1
    assert plan.has_changes


async def test_first_run_embeds_every_chunk_with_its_metadata():
    index = FakeGuidelineIndex()
    plan = await run_ingest(index)
    assert len(plan.to_upsert) == 3 and plan.to_delete == []
    stored = index.vectors["fever#onset"]
    assert stored["text"] == "Fever: Onset\nAsk when it started."
    assert stored["section"] == "Onset" and len(stored["fingerprint"]) == 64


async def test_second_run_without_changes_embeds_nothing():
    index = FakeGuidelineIndex()
    await run_ingest(index)
    index.embedded_texts.clear()
    plan = await run_ingest(index)
    assert index.embedded_texts == []
    assert not plan.has_changes and plan.unchanged == 3


async def test_only_the_changed_section_is_embedded_again():
    index = FakeGuidelineIndex()
    await run_ingest(index)
    index.embedded_texts.clear()
    await run_ingest(index, GUIDE.replace("Ask what was taken.", "Ask which medicines were taken."))
    assert index.embedded_texts == ["Fever: Medicines\nAsk which medicines were taken."]


async def test_removed_section_is_deleted():
    index = FakeGuidelineIndex()
    await run_ingest(index)
    plan = await run_ingest(index, GUIDE.replace("## Contacts\nAsk who else is ill.\n", ""))
    assert plan.to_delete == ["fever#contacts"]
    assert sorted(index.vectors) == ["fever#medicines", "fever#onset"]


async def test_stored_fingerprints_are_fetched_in_batches(monkeypatch):
    monkeypatch.setattr(ingestion, "FETCH_BATCH_SIZE", 2)
    index = FakeGuidelineIndex()
    await run_ingest(index)
    index.fetch_calls = 0
    fingerprints = await read_stored_fingerprints(index, NAMESPACE)
    assert len(fingerprints) == 3
    assert index.fetch_calls == 2


async def test_missing_index_is_created_with_the_embedding_size():
    control = FakePineconeControl()
    assert await ensure_index(control, get_settings()) is True
    created = control.created[0]
    assert created["name"] == "clinic-guidelines"
    assert created["dimension"] == EMBEDDING_DIMENSION and created["metric"] == METRIC
    assert created["spec"].cloud == "aws" and created["spec"].region == "us-east-1"


async def test_existing_index_is_left_alone():
    control = FakePineconeControl(existing={"clinic-guidelines"})
    assert await ensure_index(control, get_settings()) is False
    assert control.created == []


async def test_run_without_key_fails_with_a_clear_message(capsys):
    assert await run() == 1
    error = capsys.readouterr().err
    assert "PINECONE_API_KEY is not set" in error
    assert "Traceback" not in error


async def test_run_shows_only_the_pinecone_error_type(monkeypatch, capsys):
    async def failing_ingest(settings):
        raise PineconeException("detail that may contain account information")

    monkeypatch.setattr(ingestion, "ingest_into_pinecone", failing_ingest)
    assert await run() == 1
    error = capsys.readouterr().err
    assert "PineconeException" in error
    assert "account information" not in error


def fake_ingest_returning(plan: IngestPlan):
    async def fake_ingest(settings):
        return plan

    return fake_ingest


async def test_changes_empty_the_search_cache(monkeypatch, redis, capsys):
    await redis.set(f"{CACHE_PREFIX}:abc", "[]", ex=60)
    await redis.set("auth:blocklist:other", "1", ex=60)
    monkeypatch.setattr(ingestion, "ingest_into_pinecone", fake_ingest_returning(IngestPlan(fever_chunks(), [], 0)))
    monkeypatch.setattr(ingestion, "get_redis", lambda: redis)
    assert await run() == 0
    assert await redis.exists(f"{CACHE_PREFIX}:abc") == 0
    assert await redis.exists("auth:blocklist:other") == 1
    assert "Cleared 1 cached guideline searches." in capsys.readouterr().out


async def test_no_changes_keep_the_search_cache(monkeypatch, redis):
    await redis.set(f"{CACHE_PREFIX}:abc", "[]", ex=60)
    monkeypatch.setattr(ingestion, "ingest_into_pinecone", fake_ingest_returning(IngestPlan([], [], 3)))
    monkeypatch.setattr(ingestion, "get_redis", lambda: redis)
    assert await run() == 0
    assert await redis.exists(f"{CACHE_PREFIX}:abc") == 1


async def test_redis_down_only_warns_after_a_successful_ingest(monkeypatch, capsys):
    down = Redis.from_url(CLOSED_PORT_URL)
    monkeypatch.setattr(ingestion, "ingest_into_pinecone", fake_ingest_returning(IngestPlan(fever_chunks(), [], 0)))
    monkeypatch.setattr(ingestion, "get_redis", lambda: down)
    try:
        assert await run() == 0
    finally:
        await down.aclose()
    assert "could not be cleared" in capsys.readouterr().err
