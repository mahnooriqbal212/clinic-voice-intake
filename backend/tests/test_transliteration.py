"""Tests for the Urdu-script to Roman Urdu rewrite (scripted model, no real calls)."""

import pytest

from app.agent.prompts import TRANSLITERATION_SYSTEM_PROMPT
from app.agent.transliteration import has_urdu_script, is_believable_roman, to_roman_urdu
from tests.fake_llm import json_reply, provider_timeout, scripted

pytestmark = pytest.mark.anyio

URDU = "مجھے دو دن سے سر میں درد ہے"
ROMAN = "Mujhe do din se sar mein dard hai"


def test_urdu_script_is_recognised():
    assert has_urdu_script(URDU)
    assert has_urdu_script(f"I took Brufen {URDU}")
    assert not has_urdu_script(ROMAN)


async def test_urdu_script_is_rewritten_in_latin_letters():
    model = scripted(json_reply(text=f"  {ROMAN}  "))

    assert await to_roman_urdu(URDU, model) == ROMAN
    assert model.system_text() == TRANSLITERATION_SYSTEM_PROMPT
    assert model.human_text() == f"<<<{URDU}>>>"  # only the answer itself, marked as data


async def test_text_without_urdu_script_needs_no_model_call():
    model = scripted()

    assert await to_roman_urdu("I have a fever", model) == "I have a fever"
    assert model.calls == 0


async def test_a_failed_rewrite_keeps_the_urdu_text():
    model = scripted(provider_timeout(), provider_timeout())  # first try and the retry

    assert await to_roman_urdu(URDU, model) == URDU


@pytest.mark.parametrize(
    "reply",
    [URDU, "", ROMAN + " Please take paracetamol twice a day and rest well at home." * 3],
    ids=["still urdu script", "empty", "far longer: added text"],
)
async def test_an_unbelievable_rewrite_keeps_the_urdu_text(reply):
    assert await to_roman_urdu(URDU, scripted(json_reply(text=reply))) == URDU


def test_believable_rewrite_rules():
    assert is_believable_roman(URDU, ROMAN)
    assert not is_believable_roman(URDU, "")
    assert not is_believable_roman(URDU, f"{ROMAN} ہے")
