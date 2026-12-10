"""Language models for the intake agent: one model per job, and one safe way to ask for a JSON reply.

Each job (emergency check, answer extraction, next question, summary) names its own model in the settings,
written "<provider>:<model>", for example "groq:openai/gpt-oss-20b". Easy jobs use a small, cheap model;
only the summary uses a stronger one.

Ways this file keeps model calls cheap and safe:
- max_tokens per job: a hard ceiling on the reply length, so a reply can never run on and cost more.
  Reasoning models spend part of it on hidden thinking, so each ceiling leaves room for that.
- JSON mode: the model must answer with a small JSON object, which is short and checked field by field.
- Time limit and one retry on every call; a reply that is not the expected JSON also counts as a failure.
- Callers get either a checked reply or LLMUnavailableError, and decide the safe fallback themselves.

Logs carry the job, the error type and token counts only, never prompts or replies (they hold patient text).
"""

import logging
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import NamedTuple

import groq
import openai
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, SecretStr, ValidationError

from app.config import Settings, get_settings
from app.retry import run_with_retry

logger = logging.getLogger(__name__)

type Prompt = list[tuple[str, str]]  # (role, text) pairs, for example [("system", "..."), ("human", "...")]


class LLMProvider(StrEnum):
    """Companies whose language models the app calls."""

    GROQ = "groq"
    OPENAI = "openai"


class LLMJob(StrEnum):
    """The jobs the intake agent gives to a language model."""

    EMERGENCY = "emergency"
    EXTRACTION = "extraction"
    QUESTION = "question"
    SUMMARY = "summary"
    TRANSLITERATION = "transliteration"


@dataclass(frozen=True, slots=True)
class JobSettings:
    """Fixed settings for one job. The model name itself comes from the app settings."""

    model_setting: str  # the Settings field that names the job's model
    max_tokens: int  # reply ceiling, hidden thinking included
    reasoning_effort: str = "low"  # how much a reasoning model thinks before answering
    long_running: bool = False  # True: uses the longer summary time limit


JOBS: dict[LLMJob, JobSettings] = {
    LLMJob.EMERGENCY: JobSettings("llm_emergency_model", max_tokens=200),  # reply: {"emergency": true}
    LLMJob.EXTRACTION: JobSettings("llm_extraction_model", max_tokens=800),  # reply: a few changed fields
    LLMJob.QUESTION: JobSettings("llm_question_model", max_tokens=400),  # reply: one short question
    LLMJob.SUMMARY: JobSettings("llm_summary_model", max_tokens=2000, long_running=True),
    LLMJob.TRANSLITERATION: JobSettings("llm_transliteration_model", max_tokens=800),  # reply: the same words
}

# Model families that think before answering: they accept reasoning_effort, and OpenAI's refuse a temperature
REASONING_MODEL_PREFIXES = ("gpt-oss", "gpt-5", "o1", "o3", "o4")
JSON_REPLY = {"response_format": {"type": "json_object"}}  # the provider refuses to send anything but JSON
# Failures worth one more try: time limit reached, network problems, the provider refused or failed
LLM_ERRORS: tuple[type[Exception], ...] = (TimeoutError, OSError, openai.APIError, groq.APIError)
UNUSABLE_REPLY_ERRORS = (*LLM_ERRORS, ValidationError)  # ValidationError: the reply was not the expected JSON


class LLMUnavailableError(Exception):
    """No usable model reply (not configured, failed, too slow or wrong format). Never holds patient text."""


class LLMNotConfiguredError(LLMUnavailableError):
    """The API key for the job's provider is not set."""


class ModelChoice(NamedTuple):
    """A job's provider and model name."""

    provider: LLMProvider
    name: str

    @property
    def label(self) -> str:
        """"groq:openai/gpt-oss-20b": the form used in settings and stored with an AI draft."""
        return f"{self.provider}:{self.name}"


def parse_model_choice(choice: str) -> ModelChoice:
    """Split "<provider>:<model>" (already checked by the settings) into its two parts."""
    provider, _separator, name = choice.partition(":")
    return ModelChoice(LLMProvider(provider), name.strip())


def model_choice(job: LLMJob, settings: Settings) -> ModelChoice:
    """The model the settings name for this job."""
    return parse_model_choice(getattr(settings, JOBS[job].model_setting))


def uses_reasoning(model_name: str) -> bool:
    """True for models that think before answering ("openai/gpt-oss-20b" -> family "gpt-oss")."""
    return model_name.rpartition("/")[2].startswith(REASONING_MODEL_PREFIXES)


def api_key_for(provider: LLMProvider, settings: Settings) -> str:
    """The provider's API key, or LLMNotConfiguredError when it is not set."""
    keys: dict[LLMProvider, SecretStr | None] = {
        LLMProvider.GROQ: settings.groq_api_key,
        LLMProvider.OPENAI: settings.openai_api_key,
    }
    key = keys[provider]
    if key is None:
        raise LLMNotConfiguredError(f"The {provider} API key is not set.")
    return key.get_secret_value()


def timeout_for(job: LLMJob, settings: Settings) -> int:
    """Seconds to wait for one reply for this job."""
    return settings.llm_summary_timeout_seconds if JOBS[job].long_running else settings.llm_timeout_seconds


def build_groq_model(name: str, api_key: str, job: JobSettings, timeout_seconds: int) -> BaseChatModel:
    """A Groq chat model. max_retries=0 because run_with_retry already tries once more."""
    reasoning = uses_reasoning(name)
    return ChatGroq(
        model=name,
        api_key=api_key,
        temperature=0,  # the same input gives (nearly) the same answer: no creative variation wanted
        max_tokens=job.max_tokens,
        reasoning_effort=job.reasoning_effort if reasoning else None,
        reasoning_format="hidden" if reasoning else None,  # the thinking is not sent back to us
        request_timeout=timeout_seconds,
        max_retries=0,
        model_kwargs=JSON_REPLY,
    )


def build_openai_model(name: str, api_key: str, job: JobSettings, timeout_seconds: int) -> BaseChatModel:
    """An OpenAI chat model. Reasoning models take an effort level instead of a temperature."""
    reasoning = uses_reasoning(name)
    return ChatOpenAI(
        model=name,
        api_key=api_key,
        temperature=None if reasoning else 0,
        reasoning_effort=job.reasoning_effort if reasoning else None,
        max_tokens=job.max_tokens,
        request_timeout=timeout_seconds,
        max_retries=0,
        model_kwargs=JSON_REPLY,
    )


MODEL_BUILDERS = {LLMProvider.GROQ: build_groq_model, LLMProvider.OPENAI: build_openai_model}


@lru_cache
def get_chat_model(job: LLMJob) -> BaseChatModel:
    """The job's model, built once and reused. Raises LLMNotConfiguredError (not cached) without a key."""
    settings = get_settings()
    choice = model_choice(job, settings)
    build = MODEL_BUILDERS[choice.provider]
    return build(choice.name, api_key_for(choice.provider, settings), JOBS[job], timeout_for(job, settings))


def log_token_usage(job: LLMJob, reply: BaseMessage) -> None:
    """Log how many tokens the call used (numbers only)."""
    usage = getattr(reply, "usage_metadata", None)
    if usage:
        logger.info(
            "Model call for %s used %d input and %d output tokens",
            job,
            usage.get("input_tokens", 0),
            usage.get("output_tokens", 0),
        )


def read_reply[T: BaseModel](reply: BaseMessage, schema: type[T]) -> T:
    """Check the reply text against the expected JSON shape. Raises ValidationError if it does not fit."""
    return schema.model_validate_json(str(reply.text))


async def ask_for_json[T: BaseModel](
    job: LLMJob, prompt: Prompt, schema: type[T], model: BaseChatModel | None = None
) -> T:
    """Send the prompt to the job's model and return its reply checked against `schema`.

    Raises LLMUnavailableError when there is no usable reply after one retry. `model` replaces the job's
    configured model (tests pass a fake one).
    """
    settings = get_settings()
    chat_model = model or get_chat_model(job)

    async def ask_once() -> T:
        reply = await chat_model.ainvoke(prompt)
        log_token_usage(job, reply)
        return read_reply(reply, schema)

    try:
        return await run_with_retry(ask_once, timeout_for(job, settings), UNUSABLE_REPLY_ERRORS)
    except UNUSABLE_REPLY_ERRORS as error:
        # Only the error type: a ValidationError's text repeats the reply, which can hold patient words
        logger.warning("No usable model reply for %s (%s)", job, type(error).__name__)
        raise LLMUnavailableError(f"No usable model reply for the {job} job.") from None
