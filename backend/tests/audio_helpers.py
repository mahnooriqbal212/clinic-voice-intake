"""Synthetic recordings for tests: WAV files built in memory, and a fake speech-to-text service."""

import asyncio
import io
import wave
from dataclasses import dataclass, field
from pathlib import Path

from tests.fake_llm import Slow

AUDIO_FOLDER = Path(__file__).parent / "audio"  # short synthetic clips (computer voice) for the live test
RATE = 16000


def make_wav(seconds: float, rate: int = RATE, channels: int = 1, sample_width: int = 2) -> bytes:
    """A silent WAV recording of the given length."""
    frames = int(seconds * rate)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as clip:
        clip.setnchannels(channels)
        clip.setsampwidth(sample_width)
        clip.setframerate(rate)
        clip.writeframes(b"\x00" * frames * channels * sample_width)
    return buffer.getvalue()


@dataclass
class FakeTranscriber:
    """Plays back scripted outcomes in order: text to return, an exception to raise, or Slow.

    Records every call as (audio size, language, prompt), never needing a real service.
    """

    outcomes: list[str | Exception | Slow] = field(default_factory=list)
    calls: list[tuple[int, str | None, str]] = field(default_factory=list)

    async def __call__(self, audio: bytes, language: str | None, prompt: str) -> str:
        self.calls.append((len(audio), language, prompt))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, Slow):
            await asyncio.sleep(outcome.seconds)
            return outcome.then
        return outcome
