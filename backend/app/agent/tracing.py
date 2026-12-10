"""LangSmith tracing for agent runs, with personal details removed before anything leaves the server.

Tracing is off unless LANGSMITH_TRACING is true AND a LangSmith key is set. Every run is wrapped in an
explicit tracing context, so the setting decides, never a stray environment variable.

When tracing is on, each run gets its own LangSmith client whose anonymizer rewrites every input, output and
error text before upload:
- this intake's own patient details (full name and each part of it, phone, date of birth in common formats)
- patterns: email addresses, phone-like digit runs, CNIC numbers, dates, and "my name is ..." /
  "mera naam ..." / "میرا نام ..." phrases
Token counts, model names and step names stay visible, so cost and speed can still be studied.
"""

import re
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from datetime import date
from typing import Any

from langsmith import Client
from langsmith.run_helpers import tracing_context

from app.config import Settings, get_settings

REDACTED = "[redacted]"
MIN_NAME_PART_LENGTH = 3  # shorter name parts ("M.", "Al") would blank out ordinary words
TRACE_TAGS = ["intake-turn"]

PRIVATE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),  # email
    re.compile(r"\b\d{5}-?\d{7}-?\d\b"),  # CNIC, for example 35202-1234567-1
    re.compile(r"\b\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\b"),  # dates such as 14/05/1990 or 1990-05-14
    re.compile(r"\+?\d[\d\s()-]{5,}\d"),  # phone-like runs of 7 or more digits and separators
    re.compile(r"(?i)\b(?:my name is|i am called|mera (?:naam|nam))\s+[^\s,.!?]+(?:\s+[^\s,.!?]+)?"),
    re.compile(r"میرا نام\s+\S+(?:\s+\S+)?"),
)


def date_forms(value: date) -> list[str]:
    """A date of birth as people commonly write it."""
    return [value.isoformat(), value.strftime("%d/%m/%Y"), value.strftime("%d-%m-%Y"), value.strftime("%d.%m.%Y")]


def private_values(full_name: str, phone: str, date_of_birth: date) -> list[str]:
    """This patient's own details in the forms they may appear in, longest first (so "Ali Raza" goes before "Ali")."""
    name_parts = [part for part in full_name.split() if len(part) >= MIN_NAME_PART_LENGTH]
    digits = re.sub(r"\D", "", phone)
    values = {full_name.strip(), phone.strip(), digits, *name_parts, *date_forms(date_of_birth)}
    return sorted((value for value in values if value), key=len, reverse=True)


def redact_text(text: str, values: Sequence[str]) -> str:
    for value in values:
        text = re.sub(re.escape(value), REDACTED, text, flags=re.IGNORECASE)
    for pattern in PRIVATE_PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def redact(value: Any, values: Sequence[str]) -> Any:
    """The same JSON-like value with every text redacted (dict keys stay, they are field names)."""
    if isinstance(value, str):
        return redact_text(value, values)
    if isinstance(value, dict):
        return {key: redact(item, values) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item, values) for item in value]
    return value


def make_anonymizer(values: Sequence[str]) -> Callable[[dict], dict]:
    def anonymize(data: dict) -> dict:
        return redact(data, values)

    return anonymize


def tracing_enabled(settings: Settings) -> bool:
    return settings.langsmith_tracing and settings.langsmith_api_key is not None


@contextmanager
def traced_run(values: Sequence[str], settings: Settings | None = None) -> Generator[None, None, None]:
    """Run the block traced to LangSmith with redaction, or explicitly untraced when tracing is off."""
    settings = settings or get_settings()
    if not tracing_enabled(settings) or settings.langsmith_api_key is None:
        with tracing_context(enabled=False):
            yield
        return
    client = Client(api_key=settings.langsmith_api_key.get_secret_value(), anonymizer=make_anonymizer(values))
    with tracing_context(enabled=True, client=client, project_name=settings.langsmith_project, tags=TRACE_TAGS):
        yield
