"""Tests for the fixed-window rate limiter (real Redis)."""

import pytest

from app.errors import TooManyRequestsError, UnauthorizedError
from app.security.rate_limit import RateLimit, count_hit, enforce_limit, seconds_until_reset, too_many_requests

pytestmark = pytest.mark.anyio

KEY = "test:limit:someone"


async def test_counter_counts_and_gets_a_ttl(redis):
    assert [await count_hit(redis, KEY, 60) for _ in range(3)] == [1, 2, 3]
    assert 0 < await redis.ttl(KEY) <= 60


async def test_later_hits_do_not_extend_the_window(redis):
    await count_hit(redis, KEY, 60)
    await redis.expire(KEY, 5)  # pretend most of the window has passed
    await count_hit(redis, KEY, 60)
    assert await redis.ttl(KEY) <= 5


async def test_limit_lets_max_hits_through_then_refuses(redis):
    limit = RateLimit(max_hits=3, window_seconds=60)
    for _ in range(3):
        await enforce_limit(redis, KEY, limit)
    with pytest.raises(TooManyRequestsError) as caught:
        await enforce_limit(redis, KEY, limit)
    assert 0 < int(caught.value.headers["Retry-After"]) <= 60


async def test_separate_keys_have_separate_counts(redis):
    limit = RateLimit(max_hits=1, window_seconds=60)
    await enforce_limit(redis, "test:limit:first", limit)
    await enforce_limit(redis, "test:limit:second", limit)


async def test_window_end_resets_the_count(redis):
    limit = RateLimit(max_hits=1, window_seconds=60)
    await enforce_limit(redis, KEY, limit)
    await redis.delete(KEY)  # what Redis does by itself when the TTL ends
    await enforce_limit(redis, KEY, limit)


async def test_retry_after_is_at_least_one_second(redis):
    assert await seconds_until_reset(redis, "test:limit:missing") == 1


def test_429_carries_retry_after_and_the_standard_message():
    error = too_many_requests(42)
    assert error.status_code == 429
    assert error.headers == {"Retry-After": "42"}
    assert error.message == "Too many attempts. Please wait a little and try again."


def test_extra_headers_keep_the_class_headers():
    error = UnauthorizedError(headers={"X-Extra": "1"})
    assert error.headers == {"WWW-Authenticate": "Bearer", "X-Extra": "1"}
    assert TooManyRequestsError().headers is None
