"""What the intake assistant records: structured answers, transcript turns and the saved conversation state.

Two meanings of "empty" matter for the checklist:
  None -> not asked or not known yet
  []   -> the patient said "none" (for example no allergies)

Text fields are short on purpose: the doctor reads them quickly and every prompt that carries them stays small.
Model replies that are too long are cut to size instead of being refused.
"""

import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    model_validator,
)

from app.db.types import JSONValue

MAX_TEXT_CHARACTERS = 200  # one short note
MAX_LIST_ITEMS = 10
MAX_TOPIC_CHARACTERS = 60  # a few English words, for example "abdominal pain"
MAX_TURN_CHARACTERS = 2000  # one message in the transcript
LOWEST_SEVERITY, HIGHEST_SEVERITY = 0, 10
NOT_A_TOPIC_LETTER = re.compile(r"[^a-z ]+")
FIRST_NUMBER = re.compile(r"\d+")
# Filler a model writes for a detail nobody mentioned ("not known" is kept: the patient said it)
PLACEHOLDER_WORDS = frozenset({"unknown", "n/a", "na", "none", "not mentioned", "not specified", "not stated", "-"})


def clip_text(value: Any) -> Any:
    """Collapse spaces and cut a text to MAX_TEXT_CHARACTERS (other values pass through to be checked)."""
    return " ".join(value.split())[:MAX_TEXT_CHARACTERS] if isinstance(value, str) else value


def clip_list(value: Any) -> Any:
    """Drop empty items and keep at most MAX_LIST_ITEMS."""
    if not isinstance(value, list):
        return value
    return [item for item in value if item not in ("", None)][:MAX_LIST_ITEMS]


def clean_topic(value: Any) -> Any:
    """Keep only lower-case English letters and spaces, so a search topic can never carry digits, names in
    Urdu script or other personal details. An empty result counts as no topic."""
    if not isinstance(value, str):
        return value
    letters = " ".join(NOT_A_TOPIC_LETTER.sub(" ", value.lower()).split())
    return letters[:MAX_TOPIC_CHARACTERS].strip() or None


def read_severity(value: Any) -> Any:
    """Accept 7, "7" or "7/10"; a number outside 0 to 10 counts as not known."""
    if isinstance(value, str):
        found = FIRST_NUMBER.search(value)
        value = int(found.group()) if found else None
    if isinstance(value, int) and not LOWEST_SEVERITY <= value <= HIGHEST_SEVERITY:
        return None
    return value


ShortText = Annotated[str, BeforeValidator(clip_text), StringConstraints(min_length=1)]
ShortList = Annotated[list[ShortText], BeforeValidator(clip_list)]
Topic = Annotated[str | None, BeforeValidator(clean_topic)]
Severity = Annotated[
    Annotated[int, Field(ge=LOWEST_SEVERITY, le=HIGHEST_SEVERITY)] | None, BeforeValidator(read_severity)
]


class MatchKind(StrEnum):
    """How sure the medicine normalizer is about a generic name."""

    EXACT = "exact"  # the name is in the known list
    CLOSE = "close"  # a near spelling or the same brand family: the doctor should confirm
    NOT_RECOGNISED = "not_recognised"  # kept exactly as said, no generic name


def drop_placeholder(value: Any) -> Any:
    """A filler word a model writes for something never mentioned counts as not given."""
    if isinstance(value, str) and value.strip().casefold() in PLACEHOLDER_WORDS:
        return None
    return value


Detail = Annotated[ShortText | None, BeforeValidator(drop_placeholder)]


class MedicineMention(BaseModel):
    """A medicine as the patient mentioned it."""

    name: ShortText
    dose: Detail = None
    how_often: Detail = None


class Medicine(BaseModel):
    """A medicine as stored for the doctor: the patient's words plus the generic name, when known."""

    model_config = ConfigDict(frozen=True)

    as_said: ShortText
    generic: str | None = None
    match: MatchKind
    dose: ShortText | None = None
    how_often: ShortText | None = None


class AnswerFields(BaseModel):
    """The fields every set of answers shares. Medicines differ: mentions in updates, normalized when stored."""

    chief_complaint: ShortText | None = None  # short English, close to the patient's words
    complaint_topic: Topic = None  # a few English words naming the main complaint, used for guideline search
    onset: ShortText | None = None
    location: ShortText | None = None
    character: ShortText | None = None
    severity: Severity = None
    aggravating_relieving: ShortText | None = None
    associated_symptoms: ShortList | None = None
    allergies: ShortList | None = None
    past_history: ShortList | None = None
    family_history: ShortText | None = None
    social_history: ShortText | None = None
    pregnancy: ShortText | None = None
    patient_concerns: ShortText | None = None
    other_notes: ShortList | None = None

    @model_validator(mode="before")
    @classmethod
    def blank_means_missing(cls, data: Any) -> Any:
        """A blank text ("" or spaces) counts as not given."""
        if isinstance(data, dict):
            return {key: value for key, value in data.items() if not (isinstance(value, str) and not value.strip())}
        return data


class IntakeAnswers(AnswerFields):
    """Everything gathered so far. Frozen: a change always makes a new object, so saving is never forgotten."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    medicines: list[Medicine] | None = None


class AnswerUpdates(AnswerFields):
    """The fields a model reply changed. Unknown keys from the model are ignored."""

    model_config = ConfigDict(extra="ignore")

    medicines: Annotated[list[MedicineMention] | None, BeforeValidator(clip_list)] = None


# The fields the assistant asks about, in order. The intake is complete when none is missing.
QUESTION_PLAN: tuple[str, ...] = (
    "chief_complaint",
    "onset",
    "location",
    "character",
    "severity",
    "aggravating_relieving",
    "associated_symptoms",
    "medicines",
    "allergies",
    "past_history",
    "patient_concerns",
)


def missing_fields(answers: IntakeAnswers, skipped: frozenset[str] = frozenset()) -> list[str]:
    """Fields of the plan that are still empty, in asking order. Skipped fields were asked often enough."""
    return [field for field in QUESTION_PLAN if getattr(answers, field) is None and field not in skipped]


def known_answers_json(answers: IntakeAnswers) -> str:
    """The answers as compact JSON with empty fields left out: the assistant's memory inside a prompt."""
    return answers.model_dump_json(exclude_none=True)


class Speaker(StrEnum):
    ASSISTANT = "assistant"
    PATIENT = "patient"


class SafetyResult(StrEnum):
    """The emergency check's result for one patient answer."""

    SAFE = "safe"
    EMERGENCY = "emergency"
    FAILED = "failed"  # the check could not run: never treated as safe


class TranscriptTurn(BaseModel):
    """One message of the conversation. Patient turns carry their emergency check result."""

    role: Speaker
    text: Annotated[str, StringConstraints(min_length=1, max_length=MAX_TURN_CHARACTERS)]
    at: AwareDatetime
    check: SafetyResult | None = None


TRANSCRIPT = TypeAdapter(list[TranscriptTurn])


def read_transcript(stored: JSONValue | None) -> list[TranscriptTurn]:
    """The transcript column as turns (an empty list when nothing is stored yet)."""
    return TRANSCRIPT.validate_python(stored or [])


def dump_transcript(turns: list[TranscriptTurn]) -> JSONValue:
    """Turns as plain JSON values for the encrypted transcript column."""
    return TRANSCRIPT.dump_python(turns, mode="json")


def new_turn(role: Speaker, text: str, at: datetime, check: SafetyResult | None = None) -> TranscriptTurn:
    return TranscriptTurn(role=role, text=text, at=at, check=check)


class SavedState(BaseModel):
    """What the assistant keeps between patient messages (stored encrypted in intake_sessions.agent_state)."""

    answers: IntakeAnswers = Field(default_factory=IntakeAnswers)
    searched_topic: str | None = None  # the topic of the guidelines last searched for
    ask_counts: dict[str, int] = Field(default_factory=dict)  # how often each field was asked about
    patient_turns: int = 0


def read_state(stored: JSONValue | None) -> SavedState:
    """The agent_state column as a SavedState (a fresh one when nothing is stored yet)."""
    return SavedState.model_validate(stored) if stored else SavedState()


def dump_state(state: SavedState) -> JSONValue:
    """The state as plain JSON values for the encrypted agent_state column."""
    return state.model_dump(mode="json", exclude_none=True)
