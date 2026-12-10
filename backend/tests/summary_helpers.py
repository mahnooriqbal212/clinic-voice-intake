"""A realistic synthetic summary draft, shaped exactly as the intake assistant stores it."""

from app.agent.schemas import IntakeAnswers, MatchKind, Medicine, missing_fields
from app.agent.summary import EndReason, SummaryDraft, SummaryFlags
from app.db.models import IntakeLanguage
from app.db.types import JSONValue

DRAFT_ANSWERS = IntakeAnswers(
    chief_complaint="Headache",
    complaint_topic="headache",
    onset="2 days ago",
    severity=6,
    allergies=[],
    medicines=[
        Medicine(as_said="Panadol", generic="paracetamol", match=MatchKind.EXACT, dose="500 mg"),
        Medicine(as_said="Panadol CF", generic="paracetamol", match=MatchKind.CLOSE),
        Medicine(as_said="Herbal drops", match=MatchKind.NOT_RECOGNISED),
    ],
)


def summary_draft(overview: str | None = "Two days of headache, worse in the evening.") -> JSONValue:
    """The JSON stored in summaries.ai_draft for a finished synthetic headache intake."""
    return SummaryDraft(
        overview=overview,
        answers=DRAFT_ANSWERS,
        unanswered=missing_fields(DRAFT_ANSWERS),
        flags=SummaryFlags(emergency_detected=True, safety_check_failed=False, asked_for_advice=False),
        end_reason=EndReason.PLAN_COMPLETE,
        language=IntakeLanguage.ENGLISH,
    ).to_json()


FINISHED_TRANSCRIPT = [
    {"role": "assistant", "text": "Hello. What brings you in today?", "at": "2026-12-08T09:30:00+00:00"},
    {
        "role": "patient",
        "text": "Headache for two days, and my chest feels tight.",
        "at": "2026-12-08T09:30:20+00:00",
        "check": "emergency",
        "source": "voice",
    },
    {"role": "assistant", "text": "How strong is the headache from 0 to 10?", "at": "2026-12-08T09:30:30+00:00"},
    {"role": "patient", "text": "About 6.", "at": "2026-12-08T09:30:50+00:00", "check": "safe"},  # saved before sources
]
