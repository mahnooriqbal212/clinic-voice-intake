"""Structured-answer extractor: the agent's tool that turns one patient answer into short notes for the doctor.

The model sees only the notes so far, the last question and the new answer (never the whole conversation),
and replies with the fields that changed. Medicine names are then normalized in plain Python.
It also reports whether the patient wants to stop and whether they asked for advice, so neither needs an
extra model call.

If the model fails, the notes stay as they were and the conversation carries on.
"""

import logging
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field, StrictBool

from app.agent.llm import LLMJob, LLMUnavailableError, ask_for_json
from app.agent.medicines import medicine_key, normalize_medicines
from app.agent.prompts import extraction_prompt
from app.agent.schemas import MAX_LIST_ITEMS, QUESTION_PLAN, AnswerUpdates, IntakeAnswers, Medicine

logger = logging.getLogger(__name__)

# Lists that grow over the conversation instead of being replaced
GROWING_LISTS = frozenset({"associated_symptoms", "allergies", "past_history", "other_notes"})


class ExtractionReply(BaseModel):
    """The model's reply: the changed fields and two flags."""

    updates: AnswerUpdates = Field(default_factory=AnswerUpdates)
    wants_to_stop: StrictBool = False
    asked_for_advice: StrictBool = False


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    answers: IntakeAnswers
    wants_to_stop: bool = False
    asked_for_advice: bool = False
    understood: bool = True  # False: the model failed and the answers did not change


def merge_list(current: list[str] | None, new: list[str]) -> list[str]:
    """Add new items (ignoring repeats and case). A later "none" ([]) never erases items already given."""
    if current is None:
        return new
    seen = {item.casefold() for item in current}
    added = [item for item in new if item.casefold() not in seen]
    return (current + added)[:MAX_LIST_ITEMS]


def merge_medicines(current: list[Medicine] | None, new: list[Medicine]) -> list[Medicine]:
    """Add new medicines; a medicine mentioned again replaces its older entry (for example a corrected dose)."""
    if current is None:
        return new
    if not new:
        return current
    by_name = {medicine_key(medicine): medicine for medicine in current}
    by_name.update((medicine_key(medicine), medicine) for medicine in new)
    return list(by_name.values())[:MAX_LIST_ITEMS]


def merged_value(field: str, current: IntakeAnswers, updates: AnswerUpdates) -> object:
    """The field's new value: medicines and growing lists are merged, everything else is replaced."""
    value = getattr(updates, field)
    if field == "medicines":
        return merge_medicines(current.medicines, normalize_medicines(value))
    if field in GROWING_LISTS:
        return merge_list(getattr(current, field), value)
    return value


def is_usable_update(field: str, value: object, asked_field: str | None) -> bool:
    """An empty list ("none") counts only for the field the patient was just asked about: models fill [] into
    list fields the patient never mentioned, which would mark those questions as answered."""
    if value is None:
        return False
    return value != [] or field == asked_field


def merge_answers(current: IntakeAnswers, updates: AnswerUpdates, asked_field: str | None = None) -> IntakeAnswers:
    """A new answers object with the updates applied (the current one is never changed).

    `asked_field` is the field the last question asked about; without one, no empty list is accepted.
    """
    sent = [
        field for field in updates.model_fields_set if is_usable_update(field, getattr(updates, field), asked_field)
    ]
    return current.model_copy(update={field: merged_value(field, current, updates) for field in sent})


async def extract_answers(
    last_question: str | None,
    answer: str,
    answers: IntakeAnswers,
    model: BaseChatModel | None = None,
    asked_field: str | None = QUESTION_PLAN[0],
) -> ExtractionResult:
    """The answers with this patient answer added. Never raises for model problems.

    `asked_field` is the field the last question asked about (the greeting asks for the main problem)."""
    try:
        reply = await ask_for_json(
            LLMJob.EXTRACTION, extraction_prompt(last_question, answer, answers), ExtractionReply, model
        )
    except LLMUnavailableError:
        logger.warning("Answer extraction failed; the notes stay unchanged")
        return ExtractionResult(answers=answers, understood=False)
    return ExtractionResult(
        answers=merge_answers(answers, reply.updates, asked_field),
        wants_to_stop=reply.wants_to_stop,
        asked_for_advice=reply.asked_for_advice,
    )
