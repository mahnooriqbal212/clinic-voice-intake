"""Next-question writer: one short question about the next missing field, in the patient's language.

The model sees the known answers, the last few messages and a few guideline pieces (never the whole
conversation). Its question passes the advice guard; if the model fails or the guard fires, a fixed,
reviewed question for the same field is used instead, so the patient always gets a safe question.
"""

import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, StringConstraints

from app.agent.guardrails import looks_like_advice
from app.agent.llm import LLMJob, LLMUnavailableError, ask_for_json
from app.agent.prompts import question_prompt
from app.agent.retriever import GuidelineMatch
from app.agent.schemas import IntakeAnswers, TranscriptTurn
from app.agent.texts import template_question
from app.db.models import IntakeLanguage

logger = logging.getLogger(__name__)

MAX_QUESTION_CHARACTERS = 300  # about 25 words in any of the three languages, with room to spare


class QuestionReply(BaseModel):
    """The model's reply. A longer question is an unusable reply (the prompt asks for at most 25 words)."""

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_CHARACTERS)]


class QuestionSource(StrEnum):
    MODEL = "model"
    TEMPLATE = "template"  # the model failed or its question was blocked by the advice guard


@dataclass(frozen=True, slots=True)
class NextQuestion:
    text: str
    source: QuestionSource


def fallback_question(field: str, language: IntakeLanguage) -> NextQuestion:
    return NextQuestion(template_question(field, language), QuestionSource.TEMPLATE)


async def write_next_question(
    field: str,
    answers: IntakeAnswers,
    recent_turns: list[TranscriptTurn],
    guidelines: list[GuidelineMatch],
    language: IntakeLanguage,
    model: BaseChatModel | None = None,
) -> NextQuestion:
    """The next question about `field`. Never raises for model problems and never returns advice."""
    prompt = question_prompt(field, answers, recent_turns, guidelines, language)
    try:
        reply = await ask_for_json(LLMJob.QUESTION, prompt, QuestionReply, model)
    except LLMUnavailableError:
        logger.warning("Question model failed; a fixed question is used")
        return fallback_question(field, language)
    if looks_like_advice(reply.question):
        logger.warning("A model question was blocked by the advice guard; a fixed question is used")
        return fallback_question(field, language)
    return NextQuestion(reply.question, QuestionSource.MODEL)
