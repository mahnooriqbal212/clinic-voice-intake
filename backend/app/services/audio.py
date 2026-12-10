"""Checks on a patient's spoken answer before it is sent anywhere.

The recording arrives as the raw request body (Content-Type audio/wav) and stays in memory only: it is never
written to disk, a database or a log. Checks, cheapest first:
1. the declared size (Content-Length) and then the real size while reading, so a huge upload is refused
   without being read in full;
2. the first bytes, so only a real WAV file passes, whatever the request claims it is;
3. the length in seconds, worked out from the sound data itself (not from the header, which can lie).
"""

import io
import wave
from dataclasses import dataclass

from fastapi import Request

from app.config import get_settings
from app.errors import AudioInvalidError, AudioTooLargeError

MIN_CLIP_SECONDS = 0.5  # shorter than this is a slip of the finger, not an answer
WAV_MEDIA_TYPE = "audio/wav"
NO_RECORDING_MESSAGE = "We did not receive a recording. Please record your answer again or type it."
NOT_WAV_MESSAGE = "This recording format is not supported. Please record your answer again or type it."
TOO_SHORT_MESSAGE = "The recording is too short. Please hold the button while you speak, or type your answer."


@dataclass(frozen=True, slots=True)
class CheckedClip:
    """A recording that passed every check, with its length."""

    audio: bytes
    seconds: float


def max_upload_bytes() -> int:
    return get_settings().voice_max_kilobytes * 1024


def too_long_message() -> str:
    return f"Please keep each spoken answer under {get_settings().voice_max_seconds} seconds, or type it."


def ensure_declared_size_allowed(request: Request, limit: int) -> None:
    """Refuse at once when the request says it is larger than the limit (nothing is read)."""
    declared = request.headers.get("content-length")
    if declared is None:
        return
    if not declared.isdigit():
        raise AudioInvalidError(NO_RECORDING_MESSAGE)
    if int(declared) > limit:
        raise AudioTooLargeError()


async def read_audio_body(request: Request) -> bytes:
    """The request body, read piece by piece and refused (413) as soon as it passes the size limit."""
    limit = max_upload_bytes()
    ensure_declared_size_allowed(request, limit)
    body = bytearray()
    async for piece in request.stream():
        body.extend(piece)
        if len(body) > limit:
            raise AudioTooLargeError()
    if not body:
        raise AudioInvalidError(NO_RECORDING_MESSAGE)
    return bytes(body)


def looks_like_wav(audio: bytes) -> bool:
    """A WAV file starts with "RIFF", four size bytes, then "WAVE"."""
    return audio[:4] == b"RIFF" and audio[8:12] == b"WAVE"


def wav_seconds(audio: bytes) -> float:
    """Length of the sound data actually present. Raises AudioInvalidError for a damaged or unsupported WAV."""
    try:
        with wave.open(io.BytesIO(audio), "rb") as clip:
            rate, frame_size = clip.getframerate(), clip.getsampwidth() * clip.getnchannels()
            sound = clip.readframes(clip.getnframes())
    except (wave.Error, EOFError):
        raise AudioInvalidError(NOT_WAV_MESSAGE) from None
    if rate <= 0 or frame_size <= 0:
        raise AudioInvalidError(NOT_WAV_MESSAGE)
    return len(sound) / (rate * frame_size)


def check_clip(audio: bytes) -> CheckedClip:
    """Accept only a WAV recording between MIN_CLIP_SECONDS and the configured maximum length."""
    if not looks_like_wav(audio):
        raise AudioInvalidError(NOT_WAV_MESSAGE)
    seconds = wav_seconds(audio)
    if seconds < MIN_CLIP_SECONDS:
        raise AudioInvalidError(TOO_SHORT_MESSAGE)
    if seconds > get_settings().voice_max_seconds:
        raise AudioInvalidError(too_long_message())
    return CheckedClip(audio=audio, seconds=seconds)


async def read_checked_clip(request: Request) -> CheckedClip:
    """Read the uploaded recording and run every check on it."""
    return check_clip(await read_audio_body(request))
