"""Load the guideline files (backend/guidelines/*.md) into Pinecone.

Run inside the backend container:  python -m app.ingest_guidelines

Safe to run any number of times:
- creates the Pinecone index if it does not exist yet
- sends only new or changed chunks to be embedded (each chunk's fingerprint is compared with the stored one)
- deletes stored chunks whose section no longer exists
- empties the guideline search cache in Redis when anything changed
Messages never show the API key; Pinecone failures show the error type only.
"""

import asyncio
import sys
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Any, Protocol

from pinecone import PineconeAsyncio, ServerlessSpec
from redis.exceptions import RedisError

from app.agent.chunking import GuidelineChunk, GuidelineFileError, load_guideline_chunks
from app.agent.retriever import clear_guideline_cache
from app.config import Settings, get_settings
from app.db.pinecone import (
    EMBEDDING_DIMENSION,
    METRIC,
    PINECONE_ERRORS,
    PineconeNotConfiguredError,
    call_with_retry,
    get_vector_store,
    require_api_key,
)
from app.db.redis import close_redis, get_redis

FETCH_BATCH_SIZE = 100  # ids per fetch call, so the request address stays short
INGEST_TIMEOUT_SECONDS = 120  # creating an index or embedding every chunk can take a while


class StoredIndex(Protocol):
    """The Pinecone index calls used to read what is already stored."""

    def list(self, namespace: str) -> AsyncIterator[list[str]]: ...

    async def fetch(self, ids: Sequence[str], namespace: str) -> Any: ...


class ChunkStore(Protocol):
    """The vector store calls used to write: embed + save, and delete."""

    async def aadd_texts(self, texts: list[str], metadatas: list[dict], ids: list[str]) -> list[str]: ...

    async def adelete(self, ids: list[str]) -> None: ...


@dataclass(frozen=True)
class IngestPlan:
    """What one run changes: chunks to embed and save, ids to delete, and how many stay as they are."""

    to_upsert: list[GuidelineChunk]
    to_delete: list[str]
    unchanged: int

    @property
    def has_changes(self) -> bool:
        return bool(self.to_upsert or self.to_delete)


def plan_changes(chunks: Sequence[GuidelineChunk], stored: dict[str, str]) -> IngestPlan:
    """Compare the chunks on disk with the stored fingerprints (id -> fingerprint)."""
    to_upsert = [chunk for chunk in chunks if stored.get(chunk.id) != chunk.fingerprint]
    current_ids = {chunk.id for chunk in chunks}
    to_delete = sorted(stored.keys() - current_ids)
    return IngestPlan(to_upsert, to_delete, unchanged=len(chunks) - len(to_upsert))


def describe(plan: IngestPlan) -> str:
    """One line for the console."""
    return (
        f"Guidelines are up to date: {len(plan.to_upsert)} added or changed, "
        f"{len(plan.to_delete)} removed, {plan.unchanged} unchanged."
    )


async def ensure_index(pinecone: PineconeAsyncio, settings: Settings) -> bool:
    """Create the serverless index if it is missing (waits until it is ready). Returns True if created."""
    if await pinecone.has_index(settings.pinecone_index):
        return False
    await pinecone.create_index(
        name=settings.pinecone_index,
        dimension=EMBEDDING_DIMENSION,
        metric=METRIC,
        spec=ServerlessSpec(cloud=settings.pinecone_cloud, region=settings.pinecone_region),
    )
    return True


async def list_stored_ids(index: StoredIndex, namespace: str) -> list[str]:
    """Every chunk id stored in the namespace (Pinecone returns them page by page)."""
    return [chunk_id async for page in index.list(namespace=namespace) for chunk_id in page]


async def read_stored_fingerprints(index: StoredIndex, namespace: str) -> dict[str, str]:
    """Map each stored chunk id to the fingerprint saved in its metadata."""
    fingerprints: dict[str, str] = {}
    for batch in batched(await list_stored_ids(index, namespace), FETCH_BATCH_SIZE):
        response = await index.fetch(ids=list(batch), namespace=namespace)
        for chunk_id, vector in response.vectors.items():
            fingerprints[chunk_id] = str((vector.metadata or {}).get("fingerprint", ""))
    return fingerprints


async def apply_plan(store: ChunkStore, plan: IngestPlan) -> None:
    """Embed and save the new or changed chunks (same id = overwrite), then delete the removed ones."""
    if plan.to_upsert:
        await store.aadd_texts(
            texts=[chunk.text for chunk in plan.to_upsert],
            metadatas=[chunk.metadata() for chunk in plan.to_upsert],
            ids=[chunk.id for chunk in plan.to_upsert],
        )
    if plan.to_delete:
        await store.adelete(ids=plan.to_delete)


async def ingest(index: StoredIndex, store: ChunkStore, chunks: Sequence[GuidelineChunk], namespace: str) -> IngestPlan:
    """Bring the stored chunks in line with the chunks on disk and return what changed."""
    stored = await call_with_retry(lambda: read_stored_fingerprints(index, namespace), INGEST_TIMEOUT_SECONDS)
    plan = plan_changes(chunks, stored)
    await call_with_retry(lambda: apply_plan(store, plan), INGEST_TIMEOUT_SECONDS)
    return plan


async def ingest_into_pinecone(settings: Settings) -> IngestPlan:
    """Read the files, make sure the index exists, and sync the namespace of this environment."""
    api_key = require_api_key(settings)
    chunks = load_guideline_chunks()
    async with PineconeAsyncio(api_key=api_key) as pinecone:
        if await call_with_retry(lambda: ensure_index(pinecone, settings), INGEST_TIMEOUT_SECONDS):
            print(f"Created the Pinecone index '{settings.pinecone_index}'.")
        description = await call_with_retry(
            lambda: pinecone.describe_index(settings.pinecone_index), INGEST_TIMEOUT_SECONDS
        )
        async with pinecone.IndexAsyncio(host=description.host) as index:
            store = await get_vector_store()
            return await ingest(index, store, chunks, settings.pinecone_namespace)


async def empty_search_cache() -> None:
    """Remove cached search results so no search is answered from the old guidelines."""
    try:
        deleted = await clear_guideline_cache(get_redis())
        print(f"Cleared {deleted} cached guideline searches.")
    except RedisError as error:
        print(
            f"Warning: the guideline search cache could not be cleared ({type(error).__name__}). "
            "Old results expire by themselves within RETRIEVAL_CACHE_HOURS.",
            file=sys.stderr,
        )


async def run() -> int:
    """Sync the guidelines, print the outcome, and return the exit code (0 = success)."""
    try:
        plan = await ingest_into_pinecone(get_settings())
        print(describe(plan))
        if plan.has_changes:
            await empty_search_cache()
        return 0
    except (PineconeNotConfiguredError, GuidelineFileError) as error:
        print(f"Guidelines not loaded: {error}", file=sys.stderr)
        return 1
    except PINECONE_ERRORS as error:
        print(f"Guidelines not loaded: Pinecone could not be reached ({type(error).__name__}).", file=sys.stderr)
        return 1
    finally:
        await close_redis()


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
