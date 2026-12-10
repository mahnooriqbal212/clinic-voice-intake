"""Urdu script to Roman Urdu, for patients who chose Roman Urdu and answer by voice.

Speech-to-text writes spoken Urdu in Urdu script (there is no language code for Roman Urdu). A patient who
chose Roman Urdu reads Latin letters more easily, so the text they check before sending is rewritten in
Roman Urdu by one short call to a small, cheap model with a tiny JSON reply.

Never blocks the patient: if the call fails, or the reply does not look like the same words in Latin letters,
the Urdu-script text is returned unchanged. It is still a correct answer, and the agent reads Urdu script too.
"""

import logging
import re

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from app.agent.llm import LLMJob, LLMUnavailableError, ask_for_json
from app.agent.prompts import transliteration_prompt

logger = logging.getLogger(__name__)

# Arabic-script letters (Urdu uses this script) in their main Unicode blocks
URDU_SCRIPT = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")
MAX_LENGTH_GROWTH = 2.5  # Roman Urdu is longer than Urdu script (about 1.2-1.5x); far longer means added text
LENGTH_SLACK = 20


class RomanReply(BaseModel):
    text: str


def has_urdu_script(text: str) -> bool:
    return URDU_SCRIPT.search(text) is not None


def is_believable_roman(original: str, roman: str) -> bool:
    """Latin letters only, not empty, and not far longer than the original (no added sentences)."""
    return bool(roman) and not has_urdu_script(roman) and len(roman) <= len(original) * MAX_LENGTH_GROWTH + LENGTH_SLACK


async def to_roman_urdu(text: str, model: BaseChatModel | None = None) -> str:
    """The text in Roman Urdu, or the text unchanged when it holds no Urdu script or the rewrite fails."""
    if not has_urdu_script(text):
        return text  # already Latin letters (for example English words): no model call needed
    try:
        reply = await ask_for_json(LLMJob.TRANSLITERATION, transliteration_prompt(text), RomanReply, model)
    except LLMUnavailableError:
        logger.warning("Roman Urdu rewrite unavailable; the Urdu-script text is kept")
        return text
    roman = " ".join(reply.text.split())
    if not is_believable_roman(text, roman):
        logger.warning("Roman Urdu rewrite did not look like the same words; the Urdu-script text is kept")
        return text
    return roman
