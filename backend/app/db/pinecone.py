"""Connection to Pinecone, the vector database that holds the clinic guidelines.

An embedding is a list of numbers that captures what a text means; texts with similar meanings get similar
numbers. Pinecone creates the embeddings (model multilingual-e5-large, run on Pinecone's servers) and finds
the stored pieces closest to a question.

The e5 model expects every text to be marked: "passage" for a stored document, "query" for a question.
Marking both the same way still works but gives weaker matches.

Every call has a time limit and one retry. Callers decide what a failure means: guideline search carries on
without guidelines, the ingestion command stops with a clear message.
"""

import asyncio
from collections.abc import Awaitable, Callable
from functools import lru_cache

from aiohttp import ClientError
from langchain_pinecone import PineconeEmbeddings, PineconeVectorStore
from pinecone.exceptions import PineconeException

from app.config import Settings, get_settings

EMBEDDING_MODEL = "multilingual-e5-large"
EMBEDDING_DIMENSION = 1024  # the length of every e5-large embedding; the index must match it
METRIC = "cosine"  # similarity = the angle between two embeddings (1 = same meaning)
RETRIES = 1  # one more try after a timeout or a network error, then give up

# Failures worth one more try: time limit reached, Pinecone refused or failed, network problems
PINECONE_ERRORS: tuple[type[Exception], ...] = (TimeoutError, PineconeException, ClientError, OSError)


class PineconeNotConfiguredError(Exception):
    """PINECONE_API_KEY is not set, so guideline search is switched off."""


class QueryEmbeddings(PineconeEmbeddings):
    """PineconeEmbeddings with the async question embedding marked as a "query".

    The library's async aembed_query sends the document settings ("passage"), unlike its sync embed_query.
    """

    async def aembed_query(self, text: str) -> list[float]:
        embeddings = await self._aembed_texts(model=self.model, parameters=self.query_params, texts=[text])
        return embeddings[0]["values"]


def require_api_key(settings: Settings) -> str:
    """Return the Pinecone key, or raise PineconeNotConfiguredError if it is not set."""
    if settings.pinecone_api_key is None:
        raise PineconeNotConfiguredError("PINECONE_API_KEY is not set.")
    return settings.pinecone_api_key.get_secret_value()


@lru_cache
def build_vector_store() -> PineconeVectorStore:
    """Create the embeddings and the vector store once and reuse them.

    Both make blocking network calls when created (the model name and the index address are checked),
    so call this through get_vector_store(), which runs it outside the event loop.
    A failure is not cached: the next call tries again.
    """
    settings = get_settings()
    api_key = require_api_key(settings)
    embeddings = QueryEmbeddings(model=EMBEDDING_MODEL, pinecone_api_key=api_key)
    return PineconeVectorStore(
        embedding=embeddings,
        index_name=settings.pinecone_index,
        namespace=settings.pinecone_namespace,
        pinecone_api_key=api_key,
    )


async def get_vector_store() -> PineconeVectorStore:
    """Return the shared vector store, creating it in a worker thread the first time."""
    return await asyncio.to_thread(build_vector_store)


async def call_with_retry[T](make_call: Callable[[], Awaitable[T]], timeout_seconds: float) -> T:
    """Run a Pinecone call with a time limit, trying once more if it fails. Raises the last error."""
    for attempt in range(RETRIES + 1):
        try:
            async with asyncio.timeout(timeout_seconds):
                return await make_call()
        except PINECONE_ERRORS:
            if attempt == RETRIES:
                raise
    raise AssertionError("unreachable")  # the loop always returns or raises
