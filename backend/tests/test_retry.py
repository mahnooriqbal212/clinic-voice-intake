"""Tests for the shared time limit + one retry helper."""

import asyncio

import pytest

from app.retry import RETRIES, run_with_retry

pytestmark = pytest.mark.anyio


class Flaky:
    """A call that fails a set number of times, then answers."""

    def __init__(self, failures: int, error: Exception) -> None:
        self.failures = failures
        self.error = error
        self.calls = 0

    async def __call__(self) -> str:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return "answer"


async def test_answers_after_one_listed_failure():
    call = Flaky(failures=1, error=ValueError())
    assert await run_with_retry(call, 1, (ValueError,)) == "answer"
    assert call.calls == 2


async def test_gives_up_after_the_retry_and_raises_the_last_error():
    call = Flaky(failures=RETRIES + 1, error=ValueError("second"))
    with pytest.raises(ValueError, match="second"):
        await run_with_retry(call, 1, (ValueError,))
    assert call.calls == RETRIES + 1


async def test_an_unlisted_error_is_not_retried():
    call = Flaky(failures=1, error=KeyError())
    with pytest.raises(KeyError):
        await run_with_retry(call, 1, (ValueError,))
    assert call.calls == 1


async def test_a_slow_call_is_retried_when_timeouts_are_listed():
    calls = 0

    async def slow() -> str:
        nonlocal calls
        calls += 1
        await asyncio.sleep(1)
        return "too late"

    with pytest.raises(TimeoutError):
        await run_with_retry(slow, 0.01, (TimeoutError,))
    assert calls == RETRIES + 1
