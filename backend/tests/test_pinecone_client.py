"""Tests for the Pinecone connection helpers. No test here talks to the real Pinecone."""

import asyncio

import pytest
from pinecone.exceptions import PineconeException
from pydantic import SecretStr

from app.config import get_settings
from app.db.pinecone import (
    EMBEDDING_MODEL,
    PineconeNotConfiguredError,
    QueryEmbeddings,
    build_vector_store,
    call_with_retry,
    get_vector_store,
    require_api_key,
)
from app.retry import RETRIES

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def fresh_vector_store():
    """Each test builds the vector store from its own settings."""
    build_vector_store.cache_clear()
    yield
    build_vector_store.cache_clear()


class CountingCall:
    """A pretend Pinecone call that fails a set number of times, then answers."""

    def __init__(self, failures: int = 0, error: Exception | None = None, delay: float = 0) -> None:
        self.calls = 0
        self.failures = failures
        self.error = error or PineconeException("pretend failure")
        self.delay = delay

    async def __call__(self) -> str:
        self.calls += 1
        await asyncio.sleep(self.delay)
        if self.calls <= self.failures:
            raise self.error
        return "answer"


def test_missing_key_is_reported_by_name_only():
    with pytest.raises(PineconeNotConfiguredError, match="PINECONE_API_KEY"):
        require_api_key(get_settings())


def test_key_is_returned_when_set(monkeypatch):
    monkeypatch.setenv("PINECONE_API_KEY", "fake-pinecone-key")
    assert require_api_key(get_settings()) == "fake-pinecone-key"


async def test_vector_store_needs_a_key():
    with pytest.raises(PineconeNotConfiguredError):
        await get_vector_store()


async def test_question_embedding_is_marked_as_query(monkeypatch):
    sent = {}

    async def fake_embed(self, texts, model, parameters):
        sent.update(texts=texts, model=model, parameters=parameters)
        return [{"values": [0.1, 0.2]}]

    monkeypatch.setattr(QueryEmbeddings, "_aembed_texts", fake_embed)
    embeddings = QueryEmbeddings.model_construct(
        model=EMBEDDING_MODEL,
        pinecone_api_key=SecretStr("fake-pinecone-key"),
        query_params={"input_type": "query", "truncate": "END"},
        document_params={"input_type": "passage", "truncate": "END"},
    )
    assert await embeddings.aembed_query("headache questions") == [0.1, 0.2]
    assert sent["parameters"]["input_type"] == "query"
    assert sent["texts"] == ["headache questions"]


async def test_call_answers_first_time():
    call = CountingCall()
    assert await call_with_retry(call, timeout_seconds=1) == "answer"
    assert call.calls == 1


async def test_one_failure_is_retried():
    call = CountingCall(failures=1)
    assert await call_with_retry(call, timeout_seconds=1) == "answer"
    assert call.calls == 2


async def test_gives_up_after_the_retry():
    call = CountingCall(failures=RETRIES + 1)
    with pytest.raises(PineconeException):
        await call_with_retry(call, timeout_seconds=1)
    assert call.calls == RETRIES + 1


async def test_slow_call_times_out_and_is_retried():
    call = CountingCall(delay=1)
    with pytest.raises(TimeoutError):
        await call_with_retry(call, timeout_seconds=0.01)
    assert call.calls == RETRIES + 1


async def test_network_error_is_retried():
    call = CountingCall(failures=1, error=ConnectionResetError())
    assert await call_with_retry(call, timeout_seconds=1) == "answer"


async def test_programming_error_is_not_retried():
    call = CountingCall(failures=1, error=ValueError("bug"))
    with pytest.raises(ValueError):
        await call_with_retry(call, timeout_seconds=1)
    assert call.calls == 1
