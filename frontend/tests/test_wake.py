"""Waking a sleeping backend before any page talks to it."""

from datetime import UTC, datetime, timedelta

import requests
from streamlit.testing.v1 import AppTest

from tests.conftest import HOME
from tests.page_helpers import RUN_SECONDS, button, no_exceptions, page_text
from ui.api import Wait, timeout_for
from ui.wake import AWAKE_KEY, NOT_READY_MESSAGE, RECHECK_AFTER


def fresh_app(last_seen: datetime | None = None) -> AppTest:
    app = AppTest.from_file(HOME, default_timeout=RUN_SECONDS)
    if last_seen is not None:
        app.session_state[AWAKE_KEY] = last_seen
    return app


def test_wake_call_waits_long_enough_for_a_sleeping_backend():
    connect_seconds, reply_seconds = timeout_for(Wait.WAKE)
    assert connect_seconds == 3.05
    assert reply_seconds == 90


def test_first_visit_checks_health_once_then_shows_the_page(backend):
    backend.on("GET", "/health", {"status": "ok"})
    app = fresh_app().run()
    no_exceptions(app)
    assert len(backend.calls_to("GET", "/health")) == 1
    assert "Sign in" in page_text(app)
    app.run()
    assert len(backend.calls_to("GET", "/health")) == 1  # remembered for this tab


def test_quiet_tab_checks_again(backend):
    backend.on("GET", "/health", {"status": "ok"})
    app = fresh_app(datetime.now(UTC) - RECHECK_AFTER - timedelta(minutes=1)).run()
    no_exceptions(app)
    assert len(backend.calls_to("GET", "/health")) == 1


def test_recent_check_is_not_repeated(backend):
    app = fresh_app(datetime.now(UTC) - timedelta(minutes=2)).run()
    no_exceptions(app)
    assert backend.calls == []


def test_backend_not_answering_shows_calm_message_and_no_page(backend):
    backend.raise_on("GET", "/health", requests.ConnectionError())
    app = fresh_app().run()
    no_exceptions(app)
    text = page_text(app)
    assert NOT_READY_MESSAGE in text
    assert "Sign in" not in text
    assert [call.path for call in backend.calls] == ["/health"]


def test_try_again_shows_the_page_once_the_backend_answers(backend):
    backend.raise_on("GET", "/health", requests.ReadTimeout())
    app = fresh_app().run()
    backend.on("GET", "/health", {"status": "ok"})
    button(app, "Try again").click().run()
    no_exceptions(app)
    assert "Sign in" in page_text(app)
