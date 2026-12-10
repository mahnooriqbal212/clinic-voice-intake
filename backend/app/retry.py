"""Time limit plus one more try, for calls to outside services (Pinecone, Groq, OpenAI)."""

import asyncio
from collections.abc import Awaitable, Callable

RETRIES = 1  # one more try after a failure worth retrying, then give up


async def run_with_retry[T](
    make_call: Callable[[], Awaitable[T]],
    timeout_seconds: float,
    retry_on: tuple[type[Exception], ...],
) -> T:
    """Run a call with a time limit, trying once more if it raises one of `retry_on`. Raises the last error.

    make_call builds a fresh call each time, because an awaited call cannot be awaited again.
    A time limit reached raises TimeoutError, so include it in `retry_on` to retry slow calls.
    """
    for attempt in range(RETRIES + 1):
        try:
            async with asyncio.timeout(timeout_seconds):
                return await make_call()
        except retry_on:
            if attempt == RETRIES:
                raise
    raise AssertionError("unreachable")  # the loop always returns or raises
