"""Tests for the checks on a spoken answer (size, format and length), before any outside call."""

import pytest
from starlette.requests import Request

from app.errors import AudioInvalidError, AudioTooLargeError
from app.services.audio import (
    MIN_CLIP_SECONDS,
    NO_RECORDING_MESSAGE,
    NOT_WAV_MESSAGE,
    TOO_SHORT_MESSAGE,
    check_clip,
    looks_like_wav,
    read_audio_body,
    wav_seconds,
)
from tests.audio_helpers import make_wav

pytestmark = pytest.mark.anyio


def request_with(pieces: list[bytes], content_length: str | None = None) -> Request:
    """A request whose body arrives in the given pieces, like a real upload."""
    headers = [(b"content-length", content_length.encode())] if content_length is not None else []
    messages = [{"type": "http.request", "body": piece, "more_body": True} for piece in pieces]
    messages.append({"type": "http.request", "body": b"", "more_body": False})

    async def receive():
        return messages.pop(0)

    return Request({"type": "http", "method": "POST", "path": "/", "headers": headers}, receive)


# --- reading the body ---


async def test_body_is_read_in_full():
    audio = make_wav(1)
    assert await read_audio_body(request_with([audio[:100], audio[100:]])) == audio


async def test_declared_size_over_the_limit_is_refused_before_reading(monkeypatch):
    monkeypatch.setenv("VOICE_MAX_KILOBYTES", "1")

    with pytest.raises(AudioTooLargeError):
        await read_audio_body(request_with([], content_length="2048"))


async def test_body_over_the_limit_is_refused_while_reading(monkeypatch):
    # No Content-Length (chunked upload): the running count still stops it
    monkeypatch.setenv("VOICE_MAX_KILOBYTES", "1")

    with pytest.raises(AudioTooLargeError):
        await read_audio_body(request_with([b"x" * 600, b"x" * 600]))


async def test_empty_body_is_refused():
    with pytest.raises(AudioInvalidError) as error:
        await read_audio_body(request_with([]))
    assert error.value.message == NO_RECORDING_MESSAGE


async def test_malformed_content_length_is_refused():
    with pytest.raises(AudioInvalidError):
        await read_audio_body(request_with([b"RIFF"], content_length="lots"))


# --- format and length ---


def test_wav_is_recognised_by_its_first_bytes():
    assert looks_like_wav(make_wav(1))
    assert not looks_like_wav(b"\x1aE\xdf\xa3 webm file")
    assert not looks_like_wav(b"ID3 mp3 file")
    assert not looks_like_wav(b"")


@pytest.mark.parametrize(
    ("seconds", "rate", "channels"), [(1, 16000, 1), (2.5, 24000, 1), (3, 44100, 2)], ids=["16k", "24k", "stereo"]
)
def test_length_comes_from_the_sound_data(seconds, rate, channels):
    assert wav_seconds(make_wav(seconds, rate, channels)) == pytest.approx(seconds, abs=0.001)


def test_a_header_claiming_more_sound_than_present_does_not_lengthen_the_clip():
    cut = make_wav(4)[: 44 + 16000 * 2]  # header + one second of sound; the header still says four
    assert wav_seconds(cut) == pytest.approx(1, abs=0.001)


@pytest.mark.parametrize(
    "audio",
    [b"\x1aE\xdf\xa3 webm", b"RIFF\x00\x00\x00\x00WAVE", b"RIFF\x24\x00\x00\x00WAVEfmt "],
    ids=["webm", "header only", "cut header"],
)
def test_other_formats_and_damaged_wav_are_refused(audio):
    with pytest.raises(AudioInvalidError) as error:
        check_clip(audio)
    assert error.value.message == NOT_WAV_MESSAGE


def test_too_short_clip_is_refused():
    with pytest.raises(AudioInvalidError) as error:
        check_clip(make_wav(MIN_CLIP_SECONDS - 0.1))
    assert error.value.message == TOO_SHORT_MESSAGE


def test_too_long_clip_is_refused(monkeypatch):
    monkeypatch.setenv("VOICE_MAX_SECONDS", "2")

    with pytest.raises(AudioInvalidError) as error:
        check_clip(make_wav(2.5))
    assert "under 2 seconds" in error.value.message


def test_good_clip_passes_with_its_length():
    audio = make_wav(3)
    clip = check_clip(audio)
    assert (clip.audio, clip.seconds) == (audio, pytest.approx(3))
