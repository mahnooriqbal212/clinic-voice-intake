"""Tests for turning a spoken answer into text (fake speech-to-text, scripted rewrite model)."""

import httpx
import openai
import pytest

from app.config import get_settings
from app.db.models import IntakeLanguage
from app.errors import VOICE_FALLBACK_MESSAGE, VoiceNotUnderstoodError, VoiceUnavailableError
from app.services.audio import check_clip
from app.services.speech import (
    LANGUAGE_HINTS,
    VOCABULARY_PROMPT,
    ProviderTranscriber,
    VoiceTools,
    get_transcriber,
    spoken_answer_text,
    transcribe_clip,
)
from tests.audio_helpers import FakeTranscriber, make_wav
from tests.fake_llm import Slow, json_reply, provider_timeout, scripted

pytestmark = pytest.mark.anyio

EN, UR, ROMAN = IntakeLanguage.ENGLISH, IntakeLanguage.URDU, IntakeLanguage.ROMAN_URDU
URDU_TEXT = "مجھے دو دن سے سر میں درد ہے"
ROMAN_TEXT = "Mujhe do din se sar mein dard hai"


@pytest.fixture
def clip():
    return check_clip(make_wav(2))


def refused_upload() -> openai.BadRequestError:
    """What the provider raises for audio it cannot use: not worth a retry."""
    request = httpx.Request("POST", "https://stt.test/v1/audio/transcriptions")
    return openai.BadRequestError("bad audio", response=httpx.Response(400, request=request), body=None)


# --- speech-to-text ---


@pytest.mark.parametrize(("language", "hint"), [(EN, "en"), (UR, "ur"), (ROMAN, "ur")])
async def test_language_hint_and_vocabulary_are_sent(clip, language, hint):
    fake = FakeTranscriber(["I have a headache"])

    await transcribe_clip(clip, language, fake)

    assert fake.calls == [(len(clip.audio), hint, VOCABULARY_PROMPT)]


def test_every_intake_language_has_a_hint():
    assert set(LANGUAGE_HINTS) == set(IntakeLanguage)


async def test_text_is_tidied_and_cut_to_the_message_limit(clip):
    text = await transcribe_clip(clip, EN, FakeTranscriber(["  I have\n a   headache  "]))
    assert text == "I have a headache"

    long_text = await transcribe_clip(clip, EN, FakeTranscriber(["word " * 400]))
    assert len(long_text) == 1000


async def test_a_slow_or_dropped_call_is_tried_once_more(clip):
    fake = FakeTranscriber([provider_timeout(), "I have a fever"])

    assert await transcribe_clip(clip, EN, fake) == "I have a fever"
    assert len(fake.calls) == 2


async def test_time_limit_counts_as_a_failure(clip, monkeypatch):
    monkeypatch.setenv("STT_TIMEOUT_SECONDS", "1")
    get_settings.cache_clear()  # the clip fixture already read the settings
    fake = FakeTranscriber([Slow(1.5), Slow(1.5)])

    with pytest.raises(VoiceUnavailableError):
        await transcribe_clip(clip, EN, fake)
    assert len(fake.calls) == 2


async def test_two_failures_give_the_calm_message(clip):
    with pytest.raises(VoiceUnavailableError) as error:
        await transcribe_clip(clip, EN, FakeTranscriber([provider_timeout(), provider_timeout()]))
    assert error.value.message == VOICE_FALLBACK_MESSAGE
    assert error.value.__cause__ is None  # nothing from the provider travels with the error


async def test_a_refused_upload_is_not_retried(clip):
    fake = FakeTranscriber([refused_upload(), "never reached"])

    with pytest.raises(VoiceUnavailableError):
        await transcribe_clip(clip, EN, fake)
    assert len(fake.calls) == 1


async def test_missing_key_gives_the_calm_message(clip):
    # The fake settings have no OpenAI key
    with pytest.raises(VoiceUnavailableError):
        await transcribe_clip(clip, EN)


@pytest.mark.parametrize("heard", ["", "   ", VOCABULARY_PROMPT, VOCABULARY_PROMPT.upper().rstrip(".")])
async def test_silence_and_an_echoed_hint_count_as_not_understood(clip, heard):
    with pytest.raises(VoiceNotUnderstoodError):
        await transcribe_clip(clip, EN, FakeTranscriber([heard]))


async def test_failure_logs_never_hold_the_text(clip, caplog):
    secret_words = "my name is Ayesha Khan"
    with pytest.raises(VoiceNotUnderstoodError):
        await transcribe_clip(clip, EN, FakeTranscriber([""]))
    await spoken_answer_text(clip, EN, VoiceTools(transcriber=FakeTranscriber([secret_words])))
    assert secret_words not in caplog.text


# --- the configured provider ---


def test_configured_transcriber_uses_the_setting(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")
    monkeypatch.setenv("STT_MODEL", "groq:whisper-large-v3")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-fake")

    transcriber = get_transcriber()

    assert isinstance(transcriber, ProviderTranscriber)
    assert transcriber.model == "whisper-large-v3"
    assert transcriber.client.max_retries == 0  # our own retry is the only one


def test_default_transcriber_is_openai(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")

    transcriber = get_transcriber()

    assert transcriber.model == "gpt-4o-transcribe"
    assert isinstance(transcriber.client, openai.AsyncOpenAI)


# --- the text the patient checks ---


async def test_english_and_urdu_text_are_returned_as_heard(clip):
    rewrite = scripted()
    for language, heard in ((EN, "I have a fever"), (UR, URDU_TEXT)):
        tools = VoiceTools(transcriber=FakeTranscriber([heard]), transliteration_model=rewrite)
        assert await spoken_answer_text(clip, language, tools) == heard
    assert rewrite.calls == 0


async def test_roman_urdu_patients_get_latin_letters(clip):
    tools = VoiceTools(transcriber=FakeTranscriber([URDU_TEXT]), transliteration_model=scripted(json_reply(text=ROMAN_TEXT)))

    assert await spoken_answer_text(clip, ROMAN, tools) == ROMAN_TEXT


async def test_roman_urdu_falls_back_to_urdu_script_when_the_rewrite_fails(clip):
    rewrite = scripted(provider_timeout(), provider_timeout())
    tools = VoiceTools(transcriber=FakeTranscriber([URDU_TEXT]), transliteration_model=rewrite)

    assert await spoken_answer_text(clip, ROMAN, tools) == URDU_TEXT
