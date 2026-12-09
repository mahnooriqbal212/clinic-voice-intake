"""Tests for the guideline retriever and its Redis cache (real test Redis, fake Pinecone)."""

import logging

import pytest
from pinecone.exceptions import PineconeException
from redis.asyncio import Redis

from app.agent.chunking import MAX_CHUNK_CHARACTERS
from app.agent.retriever import (
    CACHE_PREFIX,
    MAX_QUERY_CHARACTERS,
    GuidelineMatch,
    cache_key,
    clean_query,
    clear_guideline_cache,
    retrieve_guidelines,
)
from app.config import get_settings
from app.db.pinecone import build_vector_store
from tests.fake_pinecone import FakeSearchStore, guideline_result
from tests.test_redis_client import CLOSED_PORT_URL

pytestmark = pytest.mark.anyio

QUERY = "Headache follow-up questions"
SECRET_QUERY = "unique-query-words-xyz"  # must never appear in a log line or a Redis key
STRONG = [
    guideline_result("headache", "Onset and timing", 0.91),
    guideline_result("headache", "Warning-sign questions", 0.86),
    guideline_result("fever", "Onset and pattern", 0.62),  # below the default minimum score
]


@pytest.fixture(autouse=True)
def fresh_vector_store():
    build_vector_store.cache_clear()
    yield
    build_vector_store.cache_clear()


@pytest.fixture
def redis_down():
    return Redis.from_url(CLOSED_PORT_URL)


async def test_returns_strong_matches_strongest_first(redis):
    matches = await retrieve_guidelines(QUERY, redis, FakeSearchStore(STRONG))
    assert [match.section for match in matches] == ["Onset and timing", "Warning-sign questions"]
    assert matches[0] == GuidelineMatch(
        document="headache", section="Onset and timing", text="Ask when it started.", score=0.91
    )


async def test_asks_for_top_k_with_the_cleaned_query(redis):
    store = FakeSearchStore(STRONG)
    await retrieve_guidelines("  Headache   FOLLOW-UP questions ", redis, store)
    assert store.queries == [("headache follow-up questions", 3)]


async def test_minimum_score_is_a_setting(monkeypatch, redis):
    monkeypatch.setenv("RETRIEVAL_MIN_SCORE", "0.5")
    assert len(await retrieve_guidelines(QUERY, redis, FakeSearchStore(STRONG))) == 3


async def test_long_text_is_capped(redis):
    store = FakeSearchStore([guideline_result("cough", "Breathing", 0.9, text="x" * 5000)])
    [match] = await retrieve_guidelines(QUERY, redis, store)
    assert len(match.text) == MAX_CHUNK_CHARACTERS


async def test_same_topic_is_answered_from_the_cache(redis):
    store = FakeSearchStore(STRONG)
    first = await retrieve_guidelines(QUERY, redis, store)
    second = await retrieve_guidelines(QUERY.upper() + "  ", redis, store)
    assert first == second
    assert len(store.queries) == 1


async def test_cache_key_has_a_ttl_and_no_query_text(redis):
    await retrieve_guidelines(SECRET_QUERY, redis, FakeSearchStore(STRONG))
    keys = await redis.keys("*")
    assert keys == [cache_key(clean_query(SECRET_QUERY), 3)]
    assert keys[0].startswith(f"{CACHE_PREFIX}:")
    assert SECRET_QUERY not in keys[0]
    assert 24 * 3600 - 5 < await redis.ttl(keys[0]) <= 24 * 3600


async def test_cache_keeps_weak_matches_so_a_new_minimum_applies_at_once(monkeypatch, redis):
    store = FakeSearchStore(STRONG)
    await retrieve_guidelines(QUERY, redis, store)
    monkeypatch.setenv("RETRIEVAL_MIN_SCORE", "0.5")
    get_settings.cache_clear()  # the app reads settings once; this test changes one halfway
    assert len(await retrieve_guidelines(QUERY, redis, store)) == 3
    assert len(store.queries) == 1


async def test_unreadable_cache_entry_is_replaced(redis):
    await redis.set(cache_key(clean_query(QUERY), 3), "not json", ex=60)
    store = FakeSearchStore(STRONG)
    assert len(await retrieve_guidelines(QUERY, redis, store)) == 2
    assert len(store.queries) == 1


async def test_redis_down_still_searches_pinecone(redis_down, caplog):
    store = FakeSearchStore(STRONG)
    try:
        matches = await retrieve_guidelines(SECRET_QUERY, redis_down, store)
    finally:
        await redis_down.aclose()
    assert len(matches) == 2 and len(store.queries) == 1
    assert "Guideline cache skipped" in caplog.text
    assert SECRET_QUERY not in caplog.text


async def test_pinecone_error_gives_empty_list_and_is_not_cached(redis, caplog):
    failing = FakeSearchStore(error=PineconeException("detail"))
    assert await retrieve_guidelines(SECRET_QUERY, redis, failing) == []
    assert len(failing.queries) == 2  # first try + one retry
    assert await redis.keys("*") == []
    assert "Guideline search failed (PineconeException)" in caplog.text
    assert SECRET_QUERY not in caplog.text and "detail" not in caplog.text


async def test_slow_pinecone_gives_empty_list(monkeypatch, redis):
    monkeypatch.setenv("PINECONE_TIMEOUT_SECONDS", "1")
    slow = FakeSearchStore(STRONG, delay=1.5)  # longer than the 1-second limit
    assert await retrieve_guidelines(QUERY, redis, slow) == []
    assert len(slow.queries) == 2


async def test_no_pinecone_key_gives_empty_list(redis, caplog):
    caplog.set_level(logging.WARNING)
    assert await retrieve_guidelines(QUERY, redis) == []
    assert "Pinecone is not configured" in caplog.text


@pytest.mark.parametrize("query", ["", "   \n "])
async def test_empty_query_searches_nothing(redis, query):
    store = FakeSearchStore(STRONG)
    assert await retrieve_guidelines(query, redis, store) == []
    assert store.queries == []


async def test_too_long_query_is_refused_without_logging_it(redis, caplog):
    store = FakeSearchStore(STRONG)
    long_query = SECRET_QUERY + " word" * MAX_QUERY_CHARACTERS
    assert await retrieve_guidelines(long_query, redis, store) == []
    assert store.queries == []
    assert "query too long" in caplog.text
    assert SECRET_QUERY not in caplog.text


async def test_clearing_removes_only_guideline_cache_keys(redis):
    await retrieve_guidelines(QUERY, redis, FakeSearchStore(STRONG))
    await retrieve_guidelines("fever questions", redis, FakeSearchStore(STRONG))
    await redis.set("auth:blocklist:abc", "1", ex=60)
    assert await clear_guideline_cache(redis) == 2
    assert await redis.keys("*") == ["auth:blocklist:abc"]
    assert await clear_guideline_cache(redis) == 0
