"""Models for the doctor's review of an intake summary.

The doctor's words are checked strictly and kept exactly as typed: nothing is cut short and nothing is dropped
as "filler" (the clean-up rules in app/agent/schemas.py are for model replies, not for doctors). A value that is
too long is refused with a clear message instead.

Facts written by code (flags, why the intake ended, the language, the unanswered list) are never sent by the
doctor: the server keeps them, and works the unanswered list out again from the edited answers.
"""

from typing import Annotated, Any, Self

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator

from app.agent.schemas import HIGHEST_SEVERITY, LOWEST_SEVERITY, MatchKind, MessageSource, SafetyResult, Speaker
from app.agent.summary import EndReason, SummaryFlags
from app.db.models import IntakeLanguage, IntakeStatus, SummaryStatus
from app.db.types import JSONValue

MAX_DOCTOR_TEXT_CHARACTERS = 500
MAX_DOCTOR_OVERVIEW_CHARACTERS = 2000
MAX_DOCTOR_LIST_ITEMS = 20
INTERNAL_ANSWER_FIELDS = frozenset({"complaint_topic"})  # used for guideline search only, never shown to doctors
GENERIC_NEEDED_MESSAGE = "Please give the generic name, or mark the medicine as not recognised."
NO_GENERIC_MESSAGE = "A medicine marked as not recognised has no generic name."


def blank_to_none(value: Any) -> Any:
    """An emptied form field counts as not given."""
    return None if isinstance(value, str) and not value.strip() else value


def drop_blank_items(value: Any) -> Any:
    """Empty rows left in a list are ignored. An empty list stays: it means "the patient said none"."""
    if not isinstance(value, list):
        return value
    return [item for item in value if blank_to_none(item) is not None]


DoctorText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_DOCTOR_TEXT_CHARACTERS)
]
OptionalText = Annotated[DoctorText | None, BeforeValidator(blank_to_none)]
OverviewText = Annotated[
    Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_DOCTOR_OVERVIEW_CHARACTERS)]
    | None,
    BeforeValidator(blank_to_none),
]
DoctorList = Annotated[list[DoctorText], BeforeValidator(drop_blank_items), Field(max_length=MAX_DOCTOR_LIST_ITEMS)]
DoctorSeverity = Annotated[int, Field(ge=LOWEST_SEVERITY, le=HIGHEST_SEVERITY)]


class ReviewedMedicine(BaseModel):
    """A medicine as the doctor keeps it. A generic name is present exactly when the match is not "not recognised"."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    as_said: DoctorText
    generic: OptionalText = None
    match: MatchKind
    dose: OptionalText = None
    how_often: OptionalText = None

    @model_validator(mode="after")
    def check_generic_fits_match(self) -> Self:
        if self.match is MatchKind.NOT_RECOGNISED and self.generic is not None:
            raise ValueError(NO_GENERIC_MESSAGE)
        if self.match is not MatchKind.NOT_RECOGNISED and self.generic is None:
            raise ValueError(GENERIC_NEEDED_MESSAGE)
        return self


class ReviewedAnswers(BaseModel):
    """The answer fields a doctor reads and edits (the assistant's fields without its internal search topic)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    chief_complaint: OptionalText = None
    onset: OptionalText = None
    location: OptionalText = None
    character: OptionalText = None
    severity: DoctorSeverity | None = None
    aggravating_relieving: OptionalText = None
    associated_symptoms: DoctorList | None = None
    allergies: DoctorList | None = None
    past_history: DoctorList | None = None
    family_history: OptionalText = None
    social_history: OptionalText = None
    pregnancy: OptionalText = None
    patient_concerns: OptionalText = None
    other_notes: DoctorList | None = None
    medicines: Annotated[list[ReviewedMedicine], Field(max_length=MAX_DOCTOR_LIST_ITEMS)] | None = None


def without_internal_fields(stored: Any) -> Any:
    """A stored summary with the assistant's internal answer fields left out."""
    if not isinstance(stored, dict) or not isinstance(stored.get("answers"), dict):
        return stored
    answers = {key: value for key, value in stored["answers"].items() if key not in INTERNAL_ANSWER_FIELDS}
    return {**stored, "answers": answers}


class SummaryContent(BaseModel):
    """A summary as the doctor sees it: the shape of summaries.content, and of ai_draft read the same way."""

    model_config = ConfigDict(frozen=True)

    overview: OverviewText = None  # None when no model wrote an overview and the doctor has not added one
    answers: ReviewedAnswers
    unanswered: list[str]  # planned fields with no answer, worked out by code
    flags: SummaryFlags
    end_reason: EndReason
    language: IntakeLanguage

    @classmethod
    def from_stored(cls, stored: JSONValue) -> Self:
        return cls.model_validate(without_internal_fields(stored))

    def to_json(self) -> JSONValue:
        return self.model_dump(mode="json", exclude_none=True)


class SummaryEdit(BaseModel):
    """What the doctor saves: the whole editable part, plus the revision they were looking at."""

    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=1)
    overview: OverviewText = None
    answers: ReviewedAnswers


class ApprovalRequest(BaseModel):
    """The revision the doctor read, so nobody approves a version they did not see."""

    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=1)


class DoctorSummary(SummaryContent):
    """The summary of one of the doctor's visits, with its review state."""

    status: SummaryStatus
    revision: int  # send it back with an edit or an approval
    ai_model: str  # "structured-answers" means no model wrote the overview
    approved_at: AwareDatetime | None
    approved_by_name: str | None


class SummaryChanges(BaseModel):
    """The AI's original next to the current version, and the names of the parts that differ."""

    ai_model: str
    ai_draft: SummaryContent
    current: SummaryContent
    changed_fields: list[str]  # "overview" and answer field names, in display order


class DoctorMessage(BaseModel):
    """One message of the conversation. Patient messages show how they were given and their emergency check."""

    role: Speaker
    text: str
    at: AwareDatetime
    check: SafetyResult | None  # patient messages only
    source: MessageSource | None  # patient messages only


class DoctorConversation(BaseModel):
    intake_status: IntakeStatus
    language: IntakeLanguage | None
    messages: list[DoctorMessage]
