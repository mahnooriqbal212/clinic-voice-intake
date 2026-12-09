"""Tests for the hand-search command (fake Pinecone)."""

import pytest
from pinecone.exceptions import PineconeException

import app.search_guidelines as search_command
from app.agent.retriever import GuidelineMatch
from app.db.pinecone import build_vector_store
from app.search_guidelines import format_match, run

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def fresh_vector_store():
    build_vector_store.cache_clear()
    yield
    build_vector_store.cache_clear()


def test_match_line_marks_kept_and_dropped():
    match = GuidelineMatch(document="fever", section="Onset", text="...", score=0.8123)
    assert format_match(match, 0.8) == "0.8123  kept     fever / Onset"
    assert format_match(match, 0.9) == "0.8123  dropped  fever / Onset"


async def test_prints_every_match_with_its_score(monkeypatch, capsys):
    async def fake_search(query, settings, store):
        assert query == "fever questions"
        return [GuidelineMatch(document="fever", section="Onset", text="...", score=0.85)]

    monkeypatch.setattr(search_command, "search_pinecone", fake_search)
    assert await run(["Fever", "questions"]) == 0
    assert "0.8500  kept     fever / Onset" in capsys.readouterr().out


@pytest.mark.parametrize("arguments", [[], ["x" * 301]])
async def test_missing_or_long_query_shows_usage(arguments, capsys):
    assert await run(arguments) == 1
    assert "Usage" in capsys.readouterr().err


async def test_missing_key_is_reported(capsys):
    assert await run(["fever"]) == 1
    assert "PINECONE_API_KEY is not set" in capsys.readouterr().err


async def test_pinecone_failure_shows_the_error_type_only(monkeypatch, capsys):
    async def failing_search(query, settings, store):
        raise PineconeException("private detail")

    monkeypatch.setattr(search_command, "search_pinecone", failing_search)
    assert await run(["fever"]) == 1
    error = capsys.readouterr().err
    assert "PineconeException" in error and "private detail" not in error
