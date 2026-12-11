"""The caller's real IP address behind a hosting proxy.

A proxy adds the address it received the request from to the END of X-Forwarded-For. Anything before
that came from the caller and can be made up. So the real address is the entry `proxy_count` places
from the end: with one proxy, the last entry.
"""

from collections.abc import Iterable

from starlette.types import ASGIApp, Receive, Scope, Send

FORWARDED_FOR_HEADER = b"x-forwarded-for"
REQUEST_TYPES = frozenset({"http", "websocket"})
UNKNOWN_PORT = 0


def forwarded_addresses(headers: Iterable[tuple[bytes, bytes]]) -> list[str]:
    """Every address in X-Forwarded-For, in order (several header lines are read as one list)."""
    values = (value.decode("latin-1") for name, value in headers if name.lower() == FORWARDED_FOR_HEADER)
    return [address.strip() for value in values for address in value.split(",") if address.strip()]


def address_added_by_proxies(addresses: list[str], proxy_count: int) -> str | None:
    """The address our own proxies wrote, or None when the header is too short to hold it."""
    if proxy_count == 0 or len(addresses) < proxy_count:
        return None
    return addresses[-proxy_count]


class TrustedProxyClientMiddleware:
    """Replace the request's client address with the one our hosting proxy wrote.

    The request's own scope is changed, so uvicorn's access log and every per-IP limit see the same
    address. With proxy_count 0 nothing changes.
    """

    def __init__(self, app: ASGIApp, proxy_count: int) -> None:
        self.app = app
        self.proxy_count = proxy_count

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in REQUEST_TYPES:
            address = address_added_by_proxies(forwarded_addresses(scope["headers"]), self.proxy_count)
            if address is not None:
                scope["client"] = (address, UNKNOWN_PORT)
        await self.app(scope, receive, send)
