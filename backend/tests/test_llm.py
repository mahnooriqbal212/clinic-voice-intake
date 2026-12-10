"""Tests for the model choice per job and the safe JSON call. No test here calls a real provider."""

import logging

import groq
import httpx
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from app.agent import llm
from app.agent.llm import (
    JOBS,
    LLMJob,
    LLMNotConfiguredError,
    LLMProvider,
    LLMUnavailableError,
    ModelChoice,
    ask_for_json,
    get_chat_model,
    model_choice,
    parse_model_choice,
    timeout_for,
    uses_reasoning,
)
from app.config import get_settings
from tests.fake_llm import Slow, json_reply, provider_timeout, scripted

pytestmark = pytest.mark.anyio

PROMPT = [("system", "Reply in JSON."), ("human", "Sir mein dard hai")]


class Verdict(BaseModel):
    emergency: bool


@pytest.fixture
def with_keys(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "fake-groq-key")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-openai-key")


@pytest.fixture
def quick_timeout(monkeypatch):
    """Model calls give up after 50 ms instead of seconds, so time-limit tests stay fast."""
    monkeypatch.setattr(llm, "timeout_for", lambda job, settings: 0.05)


# --- model choice ---


def test_model_choice_is_split_into_provider_and_name():
    choice = parse_model_choice("groq:openai/gpt-oss-20b")
    assert choice == ModelChoice(LLMProvider.GROQ, "openai/gpt-oss-20b")
    assert choice.label == "groq:openai/gpt-oss-20b"


def test_each_job_reads_its_own_setting(monkeypatch):
    monkeypatch.setenv("LLM_EXTRACTION_MODEL", "openai:gpt-4.1-mini")
    settings = get_settings()
    assert model_choice(LLMJob.EXTRACTION, settings) == ModelChoice(LLMProvider.OPENAI, "gpt-4.1-mini")
    assert model_choice(LLMJob.SUMMARY, settings) == ModelChoice(LLMProvider.OPENAI, "gpt-5.4-mini")


def test_every_job_has_settings():
    assert set(JOBS) == set(LLMJob)


@pytest.mark.parametrize(
    ("name", "expected"),
    [("openai/gpt-oss-20b", True), ("gpt-5.4-mini", True), ("o4-mini", True), ("gpt-4.1-mini", False),
     ("qwen/qwen3.8-27b", False)],
)
def test_reasoning_models_are_recognised(name, expected):
    assert uses_reasoning(name) is expected


def test_only_the_summary_gets_the_long_time_limit():
    settings = get_settings()
    assert timeout_for(LLMJob.SUMMARY, settings) == settings.llm_summary_timeout_seconds
    assert timeout_for(LLMJob.EMERGENCY, settings) == settings.llm_timeout_seconds


# --- building models ---


def test_missing_key_names_the_provider_only():
    with pytest.raises(LLMNotConfiguredError, match="groq API key is not set"):
        get_chat_model(LLMJob.EMERGENCY)


def test_groq_model_gets_the_job_limits(with_keys):
    model = get_chat_model(LLMJob.EMERGENCY)
    assert isinstance(model, ChatGroq)
    assert (model.model_name, model.max_tokens, model.max_retries) == ("openai/gpt-oss-20b", 200, 0)
    assert model.temperature == pytest.approx(0, abs=1e-6)  # ChatGroq sends 0 as 1e-08 (Groq's API asks for that)
    assert model.reasoning_effort == "low"
    assert model.model_kwargs == {"response_format": {"type": "json_object"}}


def test_openai_reasoning_model_gets_an_effort_and_no_temperature(with_keys):
    model = get_chat_model(LLMJob.SUMMARY)
    assert isinstance(model, ChatOpenAI)
    assert (model.model_name, model.max_tokens, model.max_retries) == ("gpt-5.4-mini", 2000, 0)
    assert (model.temperature, model.reasoning_effort) == (None, "low")


def test_openai_plain_model_gets_a_temperature_and_no_effort(with_keys, monkeypatch):
    monkeypatch.setenv("LLM_SUMMARY_MODEL", "openai:gpt-4.1-mini")
    model = get_chat_model(LLMJob.SUMMARY)
    assert (model.temperature, model.reasoning_effort) == (0, None)


def test_models_are_built_once_per_job(with_keys):
    assert get_chat_model(LLMJob.QUESTION) is get_chat_model(LLMJob.QUESTION)
    assert get_chat_model(LLMJob.QUESTION) is not get_chat_model(LLMJob.EXTRACTION)


# --- asking for JSON ---


async def test_a_good_reply_is_checked_and_returned():
    model = scripted(json_reply(emergency=True))
    assert await ask_for_json(LLMJob.EMERGENCY, PROMPT, Verdict, model) == Verdict(emergency=True)
    assert model.calls == 1
    assert model.human_text() == "Sir mein dard hai"


async def test_works_with_langchains_own_fake_model():
    model = GenericFakeChatModel(messages=iter([AIMessage(content='{"emergency": false}')]))
    assert await ask_for_json(LLMJob.EMERGENCY, PROMPT, Verdict, model) == Verdict(emergency=False)


@pytest.mark.parametrize(
    "first_problem",
    ["not json at all", json_reply(emergency="maybe"), json_reply(other=1), provider_timeout(), OSError()],
    ids=["not json", "wrong type", "missing field", "provider timeout", "network"],
)
async def test_one_bad_reply_is_tried_again(first_problem):
    model = scripted(first_problem, json_reply(emergency=False))
    assert await ask_for_json(LLMJob.EMERGENCY, PROMPT, Verdict, model) == Verdict(emergency=False)
    assert model.calls == 2


async def test_two_bad_replies_give_unavailable():
    model = scripted("not json", "still not json")
    with pytest.raises(LLMUnavailableError):
        await ask_for_json(LLMJob.EMERGENCY, PROMPT, Verdict, model)
    assert model.calls == 2


async def test_provider_errors_give_unavailable():
    error = groq.APIConnectionError(request=httpx.Request("POST", "https://llm.test"))
    with pytest.raises(LLMUnavailableError):
        await ask_for_json(LLMJob.EMERGENCY, PROMPT, Verdict, scripted(error, error))


async def test_a_slow_model_gives_unavailable(quick_timeout):
    model = scripted(Slow(1), Slow(1))
    with pytest.raises(LLMUnavailableError):
        await ask_for_json(LLMJob.EMERGENCY, PROMPT, Verdict, model)
    assert model.calls == 2


async def test_no_key_and_no_model_gives_unavailable():
    with pytest.raises(LLMUnavailableError):
        await ask_for_json(LLMJob.EMERGENCY, PROMPT, Verdict)


async def test_failures_never_reveal_the_reply(caplog):
    caplog.set_level(logging.DEBUG)
    leaky = json_reply(emergency="Ayesha Khan 0300-1234567")
    with pytest.raises(LLMUnavailableError) as error:
        await ask_for_json(LLMJob.EMERGENCY, PROMPT, Verdict, scripted(leaky, leaky))
    assert error.value.__cause__ is None and error.value.__suppress_context__
    for text in (str(error.value), caplog.text):
        assert "Ayesha" not in text and "0300" not in text and "dard" not in text
    assert "ValidationError" in caplog.text


async def test_token_usage_is_logged_as_numbers(caplog):
    caplog.set_level(logging.INFO, logger="app.agent.llm")
    await ask_for_json(LLMJob.EMERGENCY, PROMPT, Verdict, scripted(json_reply(emergency=False)))
    assert "Model call for emergency used 120 input and 8 output tokens" in caplog.text
