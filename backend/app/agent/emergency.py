"""Emergency-symptom detector: the agent's tool that checks every patient answer for a possible emergency.

One short prompt to a small, fast model with a tiny JSON reply ({"emergency": true}). Model only, no keyword
list. It runs on every answer, before the answer is turned into notes.

Fails closed: if the check cannot run (no key, provider down, too slow, odd reply), the result is FAILED,
never SAFE, and the patient is shown the fixed "We could not check your answer..." message.
"""

import logging

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, StrictBool

from app.agent.llm import LLMJob, LLMUnavailableError, ask_for_json
from app.agent.prompts import emergency_prompt
from app.agent.schemas import SafetyResult

logger = logging.getLogger(__name__)


class EmergencyVerdict(BaseModel):
    """The model's reply. StrictBool: only a real true or false counts; "yes" or "maybe" is an unusable reply."""

    emergency: StrictBool


async def check_for_emergency(
    last_question: str | None, answer: str, model: BaseChatModel | None = None
) -> SafetyResult:
    """SAFE, EMERGENCY, or FAILED when the check could not run. Never raises for model problems."""
    try:
        verdict = await ask_for_json(LLMJob.EMERGENCY, emergency_prompt(last_question, answer), EmergencyVerdict, model)
    except LLMUnavailableError:
        logger.warning("Emergency check could not run; the answer is not treated as safe")
        return SafetyResult.FAILED
    return SafetyResult.EMERGENCY if verdict.emergency else SafetyResult.SAFE
