"""Tests for POST /patient/voice/transcribe on the real app (real Postgres and Redis, fake speech-to-text)."""

import pytest

from app.config import get_settings
from app.db.models import IntakeLanguage
from app.errors import VOICE_FALLBACK_MESSAGE
from app.routers.patient import get_voice_tools
from app.services.consent import CONSENT_VERSION
from app.services.conversation import MESSAGES_PREFIX
from app.services.speech import VOICE_PREFIX, VoiceTools
from tests.audio_helpers import FakeTranscriber, make_wav
from tests.auth_helpers import intake_header
from tests.db_rows import add_patient_link, audit_entries
from tests.fake_llm import json_reply, provider_timeout, scripted

pytestmark = pytest.mark.anyio

VOICE = "/patient/voice/transcribe"
WAV_HEADERS = {"Content-Type": "audio/wav"}
URDU_TEXT = "مجھے دو دن سے سر میں درد ہے"
ROMAN_TEXT = "Mujhe do din se sar mein dard hai"


@pytest.fixture
def voice(app_client):
    """A fake speech-to-text and rewrite model for every request of the test."""
    from app.main import app

    tools = VoiceTools(transcriber=FakeTranscriber(), transliteration_model=scripted())
    app.dependency_overrides[get_voice_tools] = lambda: tools
    return tools


async def start_intake(client, db, language=IntakeLanguage.ENGLISH):
    """A link whose patient accepted the consent: (intake, headers)."""
    intake, token = await add_patient_link(db)
    headers = intake_header(token)
    response = await client.post(
        "/patient/consent", headers=headers, json={"consent_version": CONSENT_VERSION, "language": language}
    )
    assert response.status_code == 200
    return intake, headers


async def upload(client, headers, audio=None):
    return await client.post(VOICE, headers={**headers, **WAV_HEADERS}, content=make_wav(2) if audio is None else audio)


def error_code(response) -> str:
    return response.json()["error"]["code"]


# --- the happy path ---


async def test_spoken_answer_comes_back_as_text(app_client, db, voice):
    _intake, headers = await start_intake(app_client, db)
    voice.transcriber.outcomes.append("I have had a headache for two days")

    response = await upload(app_client, headers)

    assert response.status_code == 200
    assert response.json() == {"text": "I have had a headache for two days"}
    assert voice.transcriber.calls[0][1] == "en"


async def test_nothing_is_saved_or_audited(app_client, db, voice):
    intake, headers = await start_intake(app_client, db)
    transcript_before, entries_before = intake.transcript, len(await audit_entries(db))
    voice.transcriber.outcomes.append("I have a fever")

    await upload(app_client, headers)

    await db.refresh(intake)
    assert intake.transcript == transcript_before
    assert len(await audit_entries(db)) == entries_before


async def test_roman_urdu_patients_get_latin_letters(app_client, db, voice):
    _intake, headers = await start_intake(app_client, db, IntakeLanguage.ROMAN_URDU)
    voice.transcriber.outcomes.append(URDU_TEXT)
    voice.transliteration_model.outcomes.append(json_reply(text=ROMAN_TEXT))

    response = await upload(app_client, headers)

    assert response.json() == {"text": ROMAN_TEXT}
    assert voice.transcriber.calls[0][1] == "ur"


async def test_urdu_patients_keep_urdu_script(app_client, db, voice):
    _intake, headers = await start_intake(app_client, db, IntakeLanguage.URDU)
    voice.transcriber.outcomes.append(URDU_TEXT)

    response = await upload(app_client, headers)

    assert response.json() == {"text": URDU_TEXT}
    assert voice.transliteration_model.calls == 0


# --- who may use it ---


async def test_voice_needs_consent(app_client, db, voice):
    _intake, token = await add_patient_link(db)

    response = await upload(app_client, intake_header(token))

    assert response.status_code == 403
    assert error_code(response) == "consent_required"
    assert voice.transcriber.calls == []


# --- bad recordings never reach the provider ---


@pytest.mark.parametrize(
    ("audio", "status", "code"),
    [
        (b"", 400, "audio_invalid"),
        (b"\x1aE\xdf\xa3 not a wav file", 400, "audio_invalid"),
        (make_wav(0.2), 400, "audio_invalid"),
        (make_wav(61), 400, "audio_invalid"),  # about 1950 KB passes the size cap; 61 s is over the length limit
    ],
    ids=["empty", "webm", "too short", "too long"],
)
async def test_bad_recordings_are_refused_before_any_call(app_client, db, voice, audio, status, code):
    _intake, headers = await start_intake(app_client, db)

    response = await upload(app_client, headers, audio)

    assert (response.status_code, error_code(response)) == (status, code)
    assert voice.transcriber.calls == []


async def test_too_large_upload_is_refused(app_client, db, voice, monkeypatch):
    _intake, headers = await start_intake(app_client, db)
    monkeypatch.setenv("VOICE_MAX_KILOBYTES", "16")
    get_settings.cache_clear()

    response = await upload(app_client, headers, make_wav(2))  # about 63 KB

    assert (response.status_code, error_code(response)) == (413, "audio_too_large")


# --- failures: calm message, typing still works ---


async def test_provider_failure_gives_the_calm_message(app_client, db, voice):
    _intake, headers = await start_intake(app_client, db)
    voice.transcriber.outcomes.extend([provider_timeout(), provider_timeout()])

    response = await upload(app_client, headers)

    assert response.status_code == 503
    assert response.json()["error"] == {"code": "voice_unavailable", "message": VOICE_FALLBACK_MESSAGE}


async def test_silence_gives_the_calm_message(app_client, db, voice):
    _intake, headers = await start_intake(app_client, db)
    voice.transcriber.outcomes.append("   ")

    response = await upload(app_client, headers)

    assert response.status_code == 422
    assert response.json()["error"] == {"code": "voice_not_understood", "message": VOICE_FALLBACK_MESSAGE}


# --- the voice limit ---


async def test_voice_limit_counts_every_recording(app_client, db, redis, voice, monkeypatch):
    intake, headers = await start_intake(app_client, db)
    monkeypatch.setenv("PATIENT_MAX_VOICE_CLIPS", "2")
    get_settings.cache_clear()
    voice.transcriber.outcomes.append("I have a fever")

    first = await upload(app_client, headers, b"junk")  # a bad upload counts too
    second = await upload(app_client, headers)
    third = await upload(app_client, headers)

    assert [first.status_code, second.status_code, third.status_code] == [400, 200, 429]
    assert int(third.headers["Retry-After"]) >= 1
    key = f"{VOICE_PREFIX}:{intake.id}"
    assert await redis.get(key) == "3"
    assert 0 < await redis.ttl(key) <= get_settings().patient_window_minutes * 60


async def test_recordings_do_not_count_as_messages(app_client, db, redis, voice):
    intake, headers = await start_intake(app_client, db)
    voice.transcriber.outcomes.append("I have a fever")

    await upload(app_client, headers)

    assert await redis.get(f"{MESSAGES_PREFIX}:{intake.id}") is None
