"""Tests for reading the caller's real IP address behind a hosting proxy."""

import httpx2
import pytest
from fastapi import FastAPI, Request

from app.main import app as real_app
from app.security.client_address import (
    TrustedProxyClientMiddleware,
    address_added_by_proxies,
    forwarded_addresses,
)
from app.security.rate_limit import client_ip

pytestmark = pytest.mark.anyio

MADE_UP = "203.0.113.9"
REAL = "198.51.100.7"
PROXY = "192.0.2.50"


def echo_app(proxy_count: int) -> FastAPI:
    """A tiny app that replies with the address the per-IP limits would use."""
    app = FastAPI()
    app.add_middleware(TrustedProxyClientMiddleware, proxy_count=proxy_count)

    @app.get("/ip")
    def show_ip(request: Request) -> dict[str, str]:
        return {"ip": client_ip(request)}

    return app


async def seen_ip(proxy_count: int, headers: list[tuple[str, str]]) -> str:
    transport = httpx2.ASGITransport(app=echo_app(proxy_count), client=("10.0.0.1", 5000))
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
        reply = await client.get("/ip", headers=headers)
    return reply.json()["ip"]


def test_reads_every_header_line_in_order():
    headers = [(b"x-forwarded-for", f" {MADE_UP} ,, ".encode()), (b"X-Forwarded-For", REAL.encode())]
    assert forwarded_addresses(headers) == [MADE_UP, REAL]


@pytest.mark.parametrize(
    ("addresses", "proxy_count", "expected"),
    [
        ([MADE_UP, REAL], 1, REAL),
        ([MADE_UP, REAL, PROXY], 2, REAL),
        ([REAL], 1, REAL),
        ([], 1, None),
        ([REAL], 2, None),
        ([MADE_UP, REAL], 0, None),
    ],
)
def test_picks_the_entry_our_proxies_wrote(addresses, proxy_count, expected):
    assert address_added_by_proxies(addresses, proxy_count) == expected


async def test_made_up_address_is_ignored_behind_one_proxy():
    assert await seen_ip(1, [("X-Forwarded-For", f"{MADE_UP}, {REAL}")]) == REAL


async def test_without_a_proxy_the_header_is_ignored():
    assert await seen_ip(0, [("X-Forwarded-For", MADE_UP)]) == "10.0.0.1"


async def test_missing_header_keeps_the_direct_address():
    assert await seen_ip(1, []) == "10.0.0.1"


def test_real_app_uses_the_middleware():
    assert TrustedProxyClientMiddleware in [middleware.cls for middleware in real_app.user_middleware]
