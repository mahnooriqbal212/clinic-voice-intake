"""Summary drafter: the doctor's pre-visit summary, written once when the intake ends.

The structured answers gathered during the chat are already most of the summary. The stronger summary model
reads them with the conversation, adds a short neutral overview and fills or corrects fields the quick
extractor missed. Facts the code already knows for sure (emergency flags, advice requests, unanswered fields,
why the intake ended) are never left to a model.

If the model fails, or its overview looks like advice, the summary is built from the structured answers alone
(ai_model "structured-answers"), so the doctor always gets a draft. The doctor must approve every summary.
"""

import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.agent.extraction import merge_answers
from app.agent.guardrails import looks_like_advice
from app.agent.llm import LLMJob, LLMUnavailableError, ask_for_json, model_choice
from app.agent.prompts import summary_prompt
from app.agent.schemas import (
    AnswerUpdates,
    IntakeAnswers,
    SafetyResult,
    SavedState,
    Speaker,
    TranscriptTurn,
    missing_fields,
)
from app.config import get_settings
from app.db.models import IntakeLanguage
from app.db.types import JSONValue

logger = logging.getLogger(__name__)

STRUCTURED_ANSWERS_MODEL = "structured-answers"  # stored as ai_model when no model wrote the draft
MAX_OVERVIEW_CHARACTERS = 600  # about 4 short sentences


class EndReason(StrEnum):
    """Why the intake ended."""

    PLAN_COMPLETE = "plan_complete"  # every planned question was answered (or asked often enough)
    PATIENT_STOPPED = "patient_stopped"  # the patient said they want to finish
    FINISH_PRESSED = "finish_pressed"  # the patient pressed Finish
    TURN_LIMIT = "turn_limit"  # the patient message limit was reached


class SummaryFlags(BaseModel):
    """Facts taken from the conversation record by code, so the doctor can rely on them."""

    model_config = ConfigDict(frozen=True)

    emergency_detected: bool
    safety_check_failed: bool
    asked_for_advice: bool


class SummaryDraft(BaseModel):
    """The draft stored in summaries.ai_draft (and copied into the content the doctor edits)."""

    model_config = ConfigDict(frozen=True)

    overview: str | None  # None when the draft was built from the structured answers alone
    answers: IntakeAnswers
    unanswered: list[str]  # planned fields with no answer: the doctor may want to ask them
    flags: SummaryFlags
    end_reason: EndReason
    language: IntakeLanguage  # the language the patient used

    def to_json(self) -> JSONValue:
        return self.model_dump(mode="json", exclude_none=True)


class SummaryReply(BaseModel):
    """The summary model's reply."""

    overview: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_OVERVIEW_CHARACTERS)
    ]
    updates: AnswerUpdates = Field(default_factory=AnswerUpdates)


@dataclass(frozen=True, slots=True)
class DraftedSummary:
    draft: SummaryDraft
    ai_model: str  # "openai:gpt-5.4-mini", or STRUCTURED_ANSWERS_MODEL


def summary_flags(transcript: list[TranscriptTurn], saved: SavedState) -> SummaryFlags:
    checks = {turn.check for turn in transcript}
    return SummaryFlags(
        emergency_detected=SafetyResult.EMERGENCY in checks,
        safety_check_failed=SafetyResult.FAILED in checks,
        asked_for_advice=saved.asked_for_advice,
    )


def build_draft(
    answers: IntakeAnswers,
    overview: str | None,
    transcript: list[TranscriptTurn],
    saved: SavedState,
    end_reason: EndReason,
    language: IntakeLanguage,
) -> SummaryDraft:
    return SummaryDraft(
        overview=overview,
        answers=answers,
        unanswered=missing_fields(answers),
        flags=summary_flags(transcript, saved),
        end_reason=end_reason,
        language=language,
    )


def has_patient_words(transcript: list[TranscriptTurn]) -> bool:
    return any(turn.role is Speaker.PATIENT for turn in transcript)


async def draft_summary(
    transcript: list[TranscriptTurn],
    saved: SavedState,
    end_reason: EndReason,
    language: IntakeLanguage,
    model: BaseChatModel | None = None,
) -> DraftedSummary:
    """The doctor's draft. Never raises for model problems and never returns an overview that looks like advice."""

    def from_structured_answers() -> DraftedSummary:
        draft = build_draft(saved.answers, None, transcript, saved, end_reason, language)
        return DraftedSummary(draft, STRUCTURED_ANSWERS_MODEL)

    if not has_patient_words(transcript):
        return from_structured_answers()  # nothing to summarize: no model call
    try:
        reply = await ask_for_json(LLMJob.SUMMARY, summary_prompt(saved.answers, transcript), SummaryReply, model)
    except LLMUnavailableError:
        logger.warning("Summary model failed; the draft is built from the structured answers")
        return from_structured_answers()
    if looks_like_advice(reply.overview, allow_doses=True):
        logger.warning("A summary overview was blocked by the advice guard; the structured answers are used")
        return from_structured_answers()
    answers = merge_answers(saved.answers, reply.updates)
    draft = build_draft(answers, reply.overview, transcript, saved, end_reason, language)
    return DraftedSummary(draft, model_choice(LLMJob.SUMMARY, get_settings()).label)
