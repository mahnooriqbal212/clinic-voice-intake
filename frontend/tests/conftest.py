"""Shared test setup: fake settings, and a fake backend in place of the real HTTP call.

The pages call ui.api.call_backend, which sends through ui.api.send. Tests replace send with FakeBackend.send, so
the whole client (headers, error reading, sign-in renewal) runs for real while no network is used. AppTest runs
page scripts in this same process, so the replacement reaches the pages too.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

BACKEND = "http://backend.test"
os.environ["BACKEND_URL"] = BACKEND
for name in ("EMERGENCY_NUMBER", "FALLBACK_TIMEZONE"):
    os.environ.pop(name, None)

FRONTEND = Path(__file__).resolve().parents[1]
HOME = str(FRONTEND / "Home.py")


@pytest.fixture(autouse=True)
def fresh_settings():
    from ui.settings import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class FakeResponse:
    def __init__(self, status_code: int, body: Any = None, headers: dict[str, str] | None = None, raw: bytes | None = None):
        import json

        self.status_code = status_code
        self.headers = headers or {}
        self._body = body
        self.content = raw if raw is not None else (b"" if body is None else json.dumps(body).encode())

    def json(self) -> Any:
        import json

        return json.loads(self.content)


@dataclass
class Call:
    method: str
    path: str
    headers: dict[str, str]
    json: Any
    params: dict[str, Any] | None
    data: bytes | None


def error_body(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, **extra}}


@dataclass
class FakeBackend:
    """Replies registered per (method, path). An unknown call replies 404 in the backend's error shape."""

    routes: dict[tuple[str, str], FakeResponse | Exception] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)

    def on(self, method: str, path: str, body: Any = None, status: int = 200, headers: dict[str, str] | None = None) -> None:
        self.routes[(method, path)] = FakeResponse(status, body, headers)

    def fail(self, method: str, path: str, status: int, code: str, message: str, headers: dict[str, str] | None = None, **extra: Any) -> None:
        self.routes[(method, path)] = FakeResponse(status, error_body(code, message, **extra), headers)

    def raise_on(self, method: str, path: str, error: Exception) -> None:
        self.routes[(method, path)] = error

    def send(self, method, url, headers, json, params, data, timeout):
        path = url.removeprefix(BACKEND)
        self.calls.append(Call(method, path, dict(headers), json, params, data))
        reply = self.routes.get((method, path))
        if reply is None:
            return FakeResponse(404, error_body("not_found", "We could not find what you asked for."))
        if isinstance(reply, Exception):
            raise reply
        return reply

    def calls_to(self, method: str, path: str) -> list[Call]:
        return [call for call in self.calls if call.method == method and call.path == path]


@pytest.fixture
def backend(monkeypatch) -> FakeBackend:
    import ui.api

    fake = FakeBackend()
    fake.on("GET", "/health", {"status": "ok"})  # like the real backend: always answers, tests may override it
    monkeypatch.setattr(ui.api, "send", fake.send)
    return fake
