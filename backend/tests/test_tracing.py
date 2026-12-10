"""Tests for LangSmith tracing: off by default, and personal details removed when it is on (no network calls)."""

from datetime import date

import pytest
from langsmith.run_helpers import get_tracing_context

from app.agent.tracing import REDACTED, make_anonymizer, private_values, redact, redact_text, traced_run
from app.config import get_settings

VALUES = private_values("Ayesha Siddiqui", "+92 300 1234567", date(1990, 5, 14))


def use_tracing(monkeypatch, enabled: str, key: str | None) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", enabled)
    if key:
        monkeypatch.setenv("LANGSMITH_API_KEY", key)
    get_settings.cache_clear()


@pytest.mark.parametrize(
    "text",
    [
        "Ayesha Siddiqui",
        "my name is ayesha",
        "siddiqui sahiba",
        "+92 300 1234567",
        "923001234567",
        "0300-1234567",
        "born 14/05/1990",
        "1990-05-14",
        "14.05.1990",
        "write to ayesha.s@mail.test",
        "CNIC 35202-1234567-1",
        "Mera naam Zainab Bibi hai",
        "میرا نام زینب ہے",
        "my name is Bilal",
    ],
)
def test_personal_details_are_removed(text):
    redacted = redact_text(text, VALUES)
    assert REDACTED in redacted
    for word in ("Ayesha", "Siddiqui", "1234567", "1990", "Zainab", "زینب", "Bilal", "mail.test", "35202"):
        assert word.casefold() not in redacted.casefold()


@pytest.mark.parametrize(
    "text",
    ["Sar mein dard hai 2 din se", "Panadol 500 mg twice a day", "pain is 7 out of 10", "headache since Monday"],
)
def test_medical_words_stay_readable(text):
    assert redact_text(text, VALUES) == text


def test_short_name_parts_are_not_used():
    assert private_values("Al Noor", "0300 1234567", date(2000, 1, 2))[-1] != "Al"
    assert "Al" not in private_values("Al Noor", "0300 1234567", date(2000, 1, 2))


def test_nested_values_are_redacted_and_keys_kept():
    data = {"messages": [{"role": "patient", "text": "I am Ayesha, 0300 1234567"}], "count": 3, "ok": True}
    assert redact(data, VALUES) == {
        "messages": [{"role": "patient", "text": f"I am {REDACTED}, {REDACTED}"}],
        "count": 3,
        "ok": True,
    }
    assert make_anonymizer(VALUES)(data) == redact(data, VALUES)


def test_tracing_is_off_by_default():
    with traced_run(VALUES):
        context = get_tracing_context()
    assert context["enabled"] is False
    assert context["client"] is None


def test_tracing_needs_a_key_even_when_switched_on(monkeypatch):
    use_tracing(monkeypatch, "true", None)
    with traced_run(VALUES):
        assert get_tracing_context()["enabled"] is False


def test_tracing_on_uses_a_redacting_client(monkeypatch):
    use_tracing(monkeypatch, "true", "fake-langsmith-key")
    with traced_run(VALUES):
        context = get_tracing_context()
    assert context["enabled"] is True
    assert context["project_name"] == get_settings().langsmith_project
    client = context["client"]
    assert client._hide_run_inputs({"text": "Ayesha said hi"}) == {"text": f"{REDACTED} said hi"}
    assert client._hide_run_outputs({"text": "call 0300 1234567"}) == {"text": f"call {REDACTED}"}
