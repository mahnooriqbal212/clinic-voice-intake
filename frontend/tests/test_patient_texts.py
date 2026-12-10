"""Every patient sentence exists in all three languages, and errors map to calm sentences."""

import string

import pytest

from ui.api import ApiError
from ui.labels import Language
from ui.patient_texts import TEXTS, Text, as_language, error_text, text


def placeholders(sentence: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(sentence) if name}


@pytest.mark.parametrize("language", list(Language))
def test_every_sentence_exists_in_every_language(language):
    assert set(TEXTS[language]) == set(Text)


@pytest.mark.parametrize("key", list(Text))
def test_placeholders_are_the_same_in_every_language(key):
    assert len({frozenset(placeholders(TEXTS[language][key])) for language in Language}) == 1


def test_link_problem_and_wait_time_sentences():
    assert error_text(Language.ENGLISH, ApiError(401, "intake_link_invalid", "x")) == text(Language.ENGLISH, Text.LINK_ENDED)
    assert "42" in error_text(Language.URDU, ApiError(429, "too_many_requests", "x", retry_after=42))
    assert error_text(Language.ROMAN_URDU, ApiError(500, "internal_error", "Reference: ab12")) == text(Language.ROMAN_URDU, Text.GENERIC)


def test_unknown_language_falls_back_to_english():
    assert as_language(None) is Language.ENGLISH
    assert as_language("fr") is Language.ENGLISH
