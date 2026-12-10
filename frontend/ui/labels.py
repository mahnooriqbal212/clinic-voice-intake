"""Plain words for the values the backend sends (statuses, roles, answer fields, audit actions).

The backend sends short codes such as "in_progress" or "chief_complaint"; staff screens show these words instead.
Each mapping mirrors one backend enum by its values; an unknown value falls back to a readable form of the code.
"""

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    DOCTOR = "doctor"
    RECEPTIONIST = "receptionist"


class IntakeStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    EXPIRED = "expired"
    WITHDRAWN = "withdrawn"


class AppointmentStatus(StrEnum):
    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class SummaryStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"


class MatchKind(StrEnum):
    EXACT = "exact"
    CLOSE = "close"
    NOT_RECOGNISED = "not_recognised"
    CONFIRMED = "confirmed"


class SafetyResult(StrEnum):
    SAFE = "safe"
    EMERGENCY = "emergency"
    FAILED = "failed"


class Language(StrEnum):
    ENGLISH = "en"
    URDU = "ur"
    ROMAN_URDU = "ur-roman"


ROLE_LABELS: dict[str, str] = {Role.ADMIN: "Admin", Role.DOCTOR: "Doctor", Role.RECEPTIONIST: "Receptionist"}

LANGUAGE_LABELS: dict[str, str] = {Language.ENGLISH: "English", Language.URDU: "Urdu", Language.ROMAN_URDU: "Roman Urdu"}

MATCH_LABELS: dict[str, str] = {
    MatchKind.EXACT: "Known name",
    MatchKind.CLOSE: "Please confirm",
    MatchKind.NOT_RECOGNISED: "Not recognised",
    MatchKind.CONFIRMED: "Confirmed by doctor",
}

END_REASON_LABELS: dict[str, str] = {
    "plan_complete": "All planned questions were covered",
    "patient_stopped": "The patient said they wanted to stop",
    "finish_pressed": "The patient pressed Finish",
    "turn_limit": "The message limit was reached",
}

# The planned questions in asking order, then the extra fields a summary can hold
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
EXTRA_ANSWER_FIELDS: tuple[str, ...] = ("family_history", "social_history", "pregnancy", "other_notes")
ANSWER_FIELDS: tuple[str, ...] = QUESTION_PLAN + EXTRA_ANSWER_FIELDS
LIST_ANSWER_FIELDS = frozenset({"associated_symptoms", "allergies", "past_history", "other_notes"})
MEDICINES_FIELD = "medicines"
SEVERITY_FIELD = "severity"
OVERVIEW_FIELD = "overview"

ANSWER_LABELS: dict[str, str] = {
    "overview": "Overview",
    "chief_complaint": "Main concern",
    "onset": "When it started",
    "location": "Where",
    "character": "What it feels like",
    "severity": "Severity (0 to 10)",
    "aggravating_relieving": "What makes it better or worse",
    "associated_symptoms": "Other symptoms",
    "medicines": "Medicines",
    "allergies": "Allergies",
    "past_history": "Past health problems",
    "family_history": "Family history",
    "social_history": "Social history",
    "pregnancy": "Pregnancy",
    "patient_concerns": "Patient's worries",
    "other_notes": "Other notes",
}

MEDICINE_COLUMN_LABELS: dict[str, str] = {
    "as_said": "Name as said",
    "generic": "Generic name",
    "match": "Match",
    "dose": "Dose",
    "how_often": "How often",
}

AUDIT_ACTION_LABELS: dict[str, str] = {
    "login_succeeded": "Signed in",
    "login_failed": "Sign-in failed",
    "logout": "Signed out",
    "account_created": "Account created",
    "account_disabled": "Account disabled",
    "account_enabled": "Account enabled",
    "account_locked": "Sign-in locked",
    "account_unlocked": "Sign-in unlocked",
    "password_reset": "Password reset",
    "password_changed": "Password changed",
    "intake_link_created": "Intake link made",
    "intake_link_replaced": "Intake link replaced",
    "consent_given": "Consent given",
    "consent_withdrawn": "Consent withdrawn",
    "emergency_detected": "Possible emergency flagged",
    "safety_check_failed": "Safety check failed",
    "intake_completed": "Intake finished",
    "record_created": "Record created",
    "record_viewed": "Record opened",
    "record_edited": "Record edited",
    "summary_approved": "Summary approved",
}

ACTOR_LABELS: dict[str, str] = {**ROLE_LABELS, "patient": "Patient", "system": "System"}

TARGET_LABELS: dict[str, str] = {
    "user": "Staff account",
    "patient": "Patient",
    "appointment": "Visit",
    "intake_session": "Intake",
    "summary": "Summary",
}

# Words that only appear in validation replies (field names of request bodies)
FORM_FIELD_LABELS: dict[str, str] = {
    "email": "Email",
    "password": "Password",
    "current_password": "Current password",
    "new_password": "New password",
    "full_name": "Full name",
    "phone": "Phone",
    "date_of_birth": "Date of birth",
    "role": "Role",
    "scheduled_at": "Visit time",
    "duration_minutes": "Length",
    "patient_id": "Patient",
    "doctor_id": "Doctor",
    "text": "Answer",
    "search": "Search",
    "start": "Start",
    "end": "End",
    "since": "From",
    "until": "To",
    **ANSWER_LABELS,
    **MEDICINE_COLUMN_LABELS,
}


def readable(code: str | None) -> str:
    """A code such as "in_progress" written as words ("In progress"), for values no mapping knows."""
    return (code or "").replace("_", " ").replace("-", " ").strip().capitalize()


def label_for(mapping: dict[str, str], code: str | None) -> str:
    """The plain word for a code, or a readable form of the code itself."""
    return mapping.get(code or "", readable(code))
