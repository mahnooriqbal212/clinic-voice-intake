"""Live checks against the real Pinecone service. Skipped unless asked for:

    docker compose exec -e RUN_LIVE_PINECONE=1 backend pytest -v tests/test_pinecone_live.py

Needs PINECONE_API_KEY and an existing index (run python -m app.ingest_guidelines once).
Uses its own namespace and deletes it at the end, so the guidelines of any environment stay untouched.
"""

import asyncio
import math

import pytest
from pinecone import PineconeAsyncio

from app.agent.chunking import chunk_document
from app.agent.retriever import cache_key, clean_query, retrieve_guidelines, search_pinecone
from app.config import get_settings
from app.db.pinecone import EMBEDDING_MODEL, QueryEmbeddings, build_vector_store, get_vector_store
from app.ingest_guidelines import ingest
from tests.conftest import LIVE_PINECONE_API_KEY, RUN_LIVE_PINECONE

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(not (RUN_LIVE_PINECONE and LIVE_PINECONE_API_KEY), reason="live Pinecone test not requested"),
]

LIVE_NAMESPACE = "guidelines-live-test"
WAIT_SECONDS = 30  # Pinecone makes new vectors searchable within seconds, not instantly
GUIDE = """# Fever
## Onset and pattern
Ask when the fever started and whether it comes and goes.
## Travel
Ask about recent travel and the places visited.
"""


@pytest.fixture(autouse=True)
def live_settings(monkeypatch):
    monkeypatch.setenv("PINECONE_API_KEY", LIVE_PINECONE_API_KEY or "")
    monkeypatch.setenv("PINECONE_NAMESPACE", LIVE_NAMESPACE)
    get_settings.cache_clear()
    build_vector_store.cache_clear()
    yield
    build_vector_store.cache_clear()


def cosine(first: list[float], second: list[float]) -> float:
    dot = sum(a * b for a, b in zip(first, second, strict=True))
    return dot / (math.hypot(*first) * math.hypot(*second))


async def test_async_question_embedding_is_marked_as_query():
    embeddings = await asyncio.to_thread(QueryEmbeddings, model=EMBEDDING_MODEL, pinecone_api_key=LIVE_PINECONE_API_KEY)
    text = "fever questions"
    async_query = await embeddings.aembed_query(text)
    sync_query = await asyncio.to_thread(embeddings.embed_query, text)
    [as_passage] = await embeddings.aembed_documents([text])
    assert cosine(async_query, sync_query) > 0.999
    assert cosine(async_query, as_passage) < 0.999


async def wait_for_results(query: str) -> list:
    settings = get_settings()
    for _ in range(WAIT_SECONDS):
        matches = await search_pinecone(query, settings, store=None)
        if matches:
            return matches
        await asyncio.sleep(1)
    return []


async def test_ingest_then_search_round_trip(redis):
    settings = get_settings()
    store = await get_vector_store()
    try:
        async with PineconeAsyncio(api_key=LIVE_PINECONE_API_KEY) as pinecone:
            description = await pinecone.describe_index(settings.pinecone_index)
            async with pinecone.IndexAsyncio(host=description.host) as index:
                plan = await ingest(index, store, chunk_document("fever", GUIDE), LIVE_NAMESPACE)
        assert len(plan.to_upsert) == 2

        matches = await wait_for_results("questions about recent travel")
        assert matches and matches[0].section == "Travel"
        assert matches[0].score > settings.retrieval_min_score

        found = await retrieve_guidelines("questions about recent travel", redis)
        assert found[0].section == "Travel"
        assert await redis.exists(cache_key(clean_query("questions about recent travel"), settings.retrieval_top_k))
    finally:
        await store.adelete(delete_all=True)
