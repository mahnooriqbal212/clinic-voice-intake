"""Live checks against the real speech-to-text and rewrite models, with synthetic clips only. Skipped unless asked:

    docker compose exec -e RUN_LIVE_VOICE=1 backend pytest -v tests/test_voice_live.py

Needs OPENAI_API_KEY (speech-to-text) and GROQ_API_KEY (the Roman Urdu rewrite). The clips in tests/audio were
made with a computer voice from synthetic sentences. Three short transcriptions and one small model call
(about one US cent). Speech models can vary a little, so these tests check key words, not exact wording.
"""

import asyncio
import gc

import pytest

from app.agent.llm import get_chat_model
from app.agent.transliteration import has_urdu_script
from app.config import get_settings
from app.db.models import IntakeLanguage
from app.services.audio import check_clip
from app.services.speech import VoiceTools, get_transcriber, spoken_answer_text
from tests.audio_helpers import AUDIO_FOLDER
from tests.conftest import LIVE_LLM_KEYS, RUN_LIVE_VOICE

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(not (RUN_LIVE_VOICE and all(LIVE_LLM_KEYS.values())), reason="live voice test not requested"),
]

CLOSE_WAIT_SECONDS = 0.2


@pytest.fixture(autouse=True)
async def live_keys(monkeypatch):
    for name, value in LIVE_LLM_KEYS.items():
        monkeypatch.setenv(name, value or "")
    for builder in (get_settings, get_chat_model, get_transcriber):
        builder.cache_clear()
    yield
    # Each test runs on its own event loop: close this test's HTTP connections while its loop still runs
    get_chat_model.cache_clear()
    get_transcriber.cache_clear()
    gc.collect()
    await asyncio.sleep(CLOSE_WAIT_SECONDS)


def clip(name: str):
    return check_clip((AUDIO_FOLDER / name).read_bytes())


async def test_english_answer_and_medicine_name():
    text = await spoken_answer_text(clip("en_headache.wav"), IntakeLanguage.ENGLISH, VoiceTools())
    assert "headache" in text.casefold()
    assert "panadol" in text.casefold()


async def test_urdu_answer_stays_in_urdu_script():
    text = await spoken_answer_text(clip("ur_headache.wav"), IntakeLanguage.URDU, VoiceTools())
    assert has_urdu_script(text)
    assert "درد" in text  # "pain"


async def test_roman_urdu_answer_comes_back_in_latin_letters():
    text = await spoken_answer_text(clip("ur_headache.wav"), IntakeLanguage.ROMAN_URDU, VoiceTools())
    assert not has_urdu_script(text)
    assert "dard" in text.casefold()
