"""A patient's spoken answer becomes text: speech-to-text, then (for Roman Urdu) a rewrite in Latin letters.

The text is only returned to the patient, who checks or corrects it and then sends it as a normal message,
so the emergency check, note-taking and every guardrail run on exactly the words the patient approved.

The audio goes straight to the speech-to-text provider through its own SDK, never through LangChain, so it can
never reach LangSmith traces. Nothing here logs the audio or the text: only error types, sizes and lengths.

Redis key (expires by itself):
  patient:voice:<intake id>  recordings sent for one intake in the current window (20 per 15 minutes). Every
                             recording costs a paid speech-to-text call even if the patient never sends the text,
                             so it has its own counter, like a phone card with 20 calls per quarter hour.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import groq
import openai
from langchain_core.language_models import BaseChatModel
from redis.asyncio import Redis

from app.agent.llm import LLMNotConfiguredError, LLMProvider, api_key_for, parse_model_choice
from app.agent.prompts import MAX_ANSWER_CHARACTERS
from app.agent.transliteration import to_roman_urdu
from app.config import get_settings
from app.db.models import IntakeLanguage, IntakeSession
from app.errors import VoiceNotUnderstoodError, VoiceUnavailableError
from app.retry import run_with_retry
from app.security.patient_access import window_seconds
from app.security.rate_limit import RateLimit, enforce_limit
from app.services.audio import WAV_MEDIA_TYPE, CheckedClip

logger = logging.getLogger(__name__)

VOICE_PREFIX = "patient:voice"
UPLOAD_NAME = "answer.wav"  # the provider reads the format from the file name
# Language hint for the provider. Roman Urdu is spoken Urdu: it is heard as Urdu and rewritten afterwards
LANGUAGE_HINTS: dict[IntakeLanguage, str] = {
    IntakeLanguage.ENGLISH: "en",
    IntakeLanguage.URDU: "ur",
    IntakeLanguage.ROMAN_URDU: "ur",
}
# A few words the provider may hear: helps it spell common medicine names. Synthetic demonstration list.
VOCABULARY_PROMPT = "Medicines: Panadol, Brufen, Augmentin, Disprin, Flagyl, Ponstan, Risek."
# Failures worth one more try: time limit, network problems, the provider's own server failing
RETRY_ERRORS: tuple[type[Exception], ...] = (
    TimeoutError,
    OSError,
    openai.APIConnectionError,
    openai.InternalServerError,
    groq.APIConnectionError,
    groq.InternalServerError,
)
# Every failure the patient sees as "please try again or type" (a refused upload is not retried)
STT_ERRORS: tuple[type[Exception], ...] = (TimeoutError, OSError, openai.APIError, groq.APIError)


def voice_key(intake: IntakeSession) -> str:
    return f"{VOICE_PREFIX}:{intake.id}"


def voice_limit() -> RateLimit:
    return RateLimit(max_hits=get_settings().patient_max_voice_clips, window_seconds=window_seconds())


async def count_voice_clip(redis: Redis, intake: IntakeSession) -> None:
    """Count one recording for the intake (429 with Retry-After once over the limit; 503 if Redis is down)."""
    await enforce_limit(redis, voice_key(intake), voice_limit())


class Transcriber(Protocol):
    """Anything that turns a WAV recording into text (the real provider, or a fake in tests)."""

    async def __call__(self, audio: bytes, language: str | None, prompt: str) -> str: ...


type SpeechClient = openai.AsyncOpenAI | groq.AsyncGroq


@dataclass(frozen=True, slots=True)
class ProviderTranscriber:
    """Speech-to-text through the provider's SDK. OpenAI's and Groq's speak the same API."""

    client: SpeechClient
    model: str

    async def __call__(self, audio: bytes, language: str | None, prompt: str) -> str:
        reply = await self.client.audio.transcriptions.create(
            file=(UPLOAD_NAME, audio, WAV_MEDIA_TYPE),
            model=self.model,
            language=language,
            prompt=prompt,
            response_format="json",
        )
        return reply.text


def build_openai_client(api_key: str, timeout_seconds: int) -> SpeechClient:
    """max_retries=0 because run_with_retry already tries once more."""
    return openai.AsyncOpenAI(api_key=api_key, timeout=timeout_seconds, max_retries=0)


def build_groq_client(api_key: str, timeout_seconds: int) -> SpeechClient:
    return groq.AsyncGroq(api_key=api_key, timeout=timeout_seconds, max_retries=0)


CLIENT_BUILDERS: dict[LLMProvider, Callable[[str, int], SpeechClient]] = {
    LLMProvider.OPENAI: build_openai_client,
    LLMProvider.GROQ: build_groq_client,
}


@lru_cache
def get_transcriber() -> Transcriber:
    """The configured speech-to-text model, built once. Raises LLMNotConfiguredError (not cached) without a key."""
    settings = get_settings()
    choice = parse_model_choice(settings.stt_model)
    client = CLIENT_BUILDERS[choice.provider](api_key_for(choice.provider, settings), settings.stt_timeout_seconds)
    return ProviderTranscriber(client=client, model=choice.name)


@dataclass(frozen=True, slots=True)
class VoiceTools:
    """What turning speech into text calls. None means the configured service (tests pass fakes)."""

    transcriber: Transcriber | None = None
    transliteration_model: BaseChatModel | None = None


def clean_transcript(text: str) -> str:
    """Spaces collapsed, cut to the longest answer a message may carry."""
    return " ".join(text.split())[:MAX_ANSWER_CHARACTERS]


def is_prompt_echo(text: str) -> bool:
    """On silence, speech models sometimes return the vocabulary hint itself instead of nothing."""
    return text.casefold().strip(" .") == VOCABULARY_PROMPT.casefold().strip(" .")


async def transcribe_clip(clip: CheckedClip, language: IntakeLanguage, transcriber: Transcriber | None = None) -> str:
    """The words heard in the clip. VoiceUnavailableError (503) on failure, VoiceNotUnderstoodError (422) if none."""
    try:
        listen = transcriber or get_transcriber()
        heard = await run_with_retry(
            lambda: listen(clip.audio, LANGUAGE_HINTS[language], VOCABULARY_PROMPT),
            get_settings().stt_timeout_seconds,
            RETRY_ERRORS,
        )
    except (LLMNotConfiguredError, *STT_ERRORS) as error:
        logger.warning("Speech-to-text failed for a %.1f s clip (%s)", clip.seconds, type(error).__name__)
        raise VoiceUnavailableError() from None
    text = clean_transcript(heard)
    if not text or is_prompt_echo(text):
        raise VoiceNotUnderstoodError()
    return text


async def spoken_answer_text(clip: CheckedClip, language: IntakeLanguage, tools: VoiceTools) -> str:
    """The text the patient will check before sending: in Roman Urdu when that is their language."""
    text = await transcribe_clip(clip, language, tools.transcriber)
    if language is IntakeLanguage.ROMAN_URDU:
        return clean_transcript(await to_roman_urdu(text, tools.transliteration_model))
    return text
