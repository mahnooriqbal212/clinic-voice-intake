"""Search the clinic guidelines: the agent's guideline retriever tool.

Privacy: the query is sent to Pinecone's servers. Pass only a short topic written by the agent, for example
"headache follow-up questions", never the patient's own words, name or any other personal detail.

A search never stops an intake. If Pinecone is not configured, slow or failing, the result is an empty list
and the agent carries on with its general questions. Logs carry the error type only, never the query.

Results are cached in Redis:
- key:   rag:guidelines:<SHA-256 of top_k + cleaned query>  (a fingerprint, so the query text is not in Redis)
- value: the matches as JSON
- TTL:   RETRIEVAL_CACHE_HOURS, so old answers disappear by themselves
The cache is only a shortcut: if Redis is down, the search goes straight to Pinecone (fail open).
The ingestion command empties the cache whenever the guidelines change.
"""

import hashlib
import logging
from typing import Protocol

from langchain_core.documents import Document
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.agent.chunking import MAX_CHUNK_CHARACTERS
from app.config import Settings, get_settings
from app.db.pinecone import PINECONE_ERRORS, PineconeNotConfiguredError, call_with_retry, get_vector_store

logger = logging.getLogger(__name__)

MAX_QUERY_CHARACTERS = 300  # a topic, not a conversation
CACHE_PREFIX = "rag:guidelines"
SECONDS_PER_HOUR = 3600
SCORE_DECIMALS = 4


class VectorSearch(Protocol):
    """The one vector store method the retriever uses (PineconeVectorStore has it)."""

    async def asimilarity_search_with_score(self, query: str, k: int = 4) -> list[tuple[Document, float]]: ...


class GuidelineMatch(BaseModel):
    """One guideline piece found for a query. score: 0 to 1, higher = closer in meaning."""

    model_config = ConfigDict(frozen=True)

    document: str
    section: str
    text: str
    score: float


MATCH_LIST = TypeAdapter(list[GuidelineMatch])  # turns a list of matches into JSON and back


def clean_query(query: str) -> str:
    """Trim, collapse spaces and lower-case, so the same topic always gives the same cache key."""
    return " ".join(query.split()).casefold()


def cache_key(query: str, top_k: int) -> str:
    """rag:guidelines:<fingerprint>. The fingerprint hides the query text and keeps keys short."""
    digest = hashlib.sha256(f"{top_k}|{query}".encode("utf-8")).hexdigest()
    return f"{CACHE_PREFIX}:{digest}"


def to_match(document: Document, score: float) -> GuidelineMatch:
    """Turn one vector store result into a small match (text capped, so a prompt never grows by surprise)."""
    return GuidelineMatch(
        document=str(document.metadata.get("document", "")),
        section=str(document.metadata.get("section", "")),
        text=document.page_content[:MAX_CHUNK_CHARACTERS],
        score=round(score, SCORE_DECIMALS),
    )


def keep_strong_matches(matches: list[GuidelineMatch], min_score: float) -> list[GuidelineMatch]:
    """Drop weak matches: an unrelated piece only costs tokens and can mislead the agent."""
    return [match for match in matches if match.score >= min_score]


async def read_cached(redis: Redis, key: str) -> list[GuidelineMatch] | None:
    """Return the cached matches, or None when there are none or Redis cannot be read."""
    try:
        raw = await redis.get(key)
    except RedisError as error:
        logger.warning("Guideline cache skipped (%s)", type(error).__name__)
        return None
    if raw is None:
        return None
    try:
        return MATCH_LIST.validate_json(raw)
    except ValidationError:
        return None  # an unreadable entry is treated as missing and replaced


async def write_cached(redis: Redis, key: str, matches: list[GuidelineMatch], ttl_seconds: int) -> None:
    """Save the matches with a TTL. A Redis problem only means the next search asks Pinecone again."""
    try:
        await redis.set(key, MATCH_LIST.dump_json(matches), ex=ttl_seconds)
    except RedisError as error:
        logger.warning("Guideline cache not saved (%s)", type(error).__name__)


async def search_pinecone(query: str, settings: Settings, store: VectorSearch | None) -> list[GuidelineMatch]:
    """Embed the query and find the closest guideline pieces, with a time limit and one retry."""

    async def search() -> list[tuple[Document, float]]:
        vector_store = store or await get_vector_store()
        return await vector_store.asimilarity_search_with_score(query, k=settings.retrieval_top_k)

    results = await call_with_retry(search, settings.pinecone_timeout_seconds)
    return [to_match(document, score) for document, score in results]


async def find_matches(query: str, redis: Redis, settings: Settings, store: VectorSearch | None) -> list[GuidelineMatch]:
    """Answer from the cache when possible; otherwise search Pinecone and cache the answer."""
    key = cache_key(query, settings.retrieval_top_k)
    cached = await read_cached(redis, key)
    if cached is not None:
        return cached
    matches = await search_pinecone(query, settings, store)
    await write_cached(redis, key, matches, settings.retrieval_cache_hours * SECONDS_PER_HOUR)
    return matches


async def retrieve_guidelines(query: str, redis: Redis, store: VectorSearch | None = None) -> list[GuidelineMatch]:
    """Return the few guideline pieces closest to a short topic query, strongest first. Never raises for
    Pinecone or Redis problems: the answer is then an empty list."""
    settings = get_settings()
    cleaned = clean_query(query)
    if not cleaned:
        return []
    if len(cleaned) > MAX_QUERY_CHARACTERS:
        logger.warning("Guideline search skipped: query too long (%d characters)", len(cleaned))
        return []
    try:
        matches = await find_matches(cleaned, redis, settings, store)
    except PineconeNotConfiguredError:
        logger.warning("Guideline search skipped: Pinecone is not configured")
        return []
    except PINECONE_ERRORS as error:
        logger.error("Guideline search failed (%s)", type(error).__name__)
        return []
    return keep_strong_matches(matches, settings.retrieval_min_score)


async def clear_guideline_cache(redis: Redis) -> int:
    """Delete every cached search result and return how many were deleted (used after the guidelines change).

    SCAN walks the keys in small steps, so Redis is never blocked the way KEYS would block it.
    """
    keys = [key async for key in redis.scan_iter(match=f"{CACHE_PREFIX}:*", count=100)]
    if not keys:
        return 0
    return await redis.delete(*keys)
