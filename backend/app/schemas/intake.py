"""Models for patient intake links and the patient's own intake session."""

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.db.models import IntakeLanguage, IntakeStatus
from app.db.models.intake_session import CONSENT_VERSION_MAX_LENGTH


class IntakeLinkReply(BaseModel):
    """A new patient link. It is shown once: only its hash is stored, so it can be replaced but never shown again."""

    link: str
    expires_at: AwareDatetime
    intake_status: IntakeStatus


class PatientSession(BaseModel):
    """What a patient sees about their own intake: enough to know the link is theirs, nothing more.

    Never their phone, date of birth or full name, never any id, never the transcript or a summary.
    """

    status: IntakeStatus
    consent_needed: bool
    language: IntakeLanguage | None
    link_expires_at: AwareDatetime
    visit_starts_at: AwareDatetime
    doctor_name: str
    consent_version: str
    consent_texts: dict[IntakeLanguage, str]


class ConsentRequest(BaseModel):
    """The patient accepts the consent text with this version, and chooses the language of their intake."""

    model_config = ConfigDict(extra="forbid")

    consent_version: str = Field(min_length=1, max_length=CONSENT_VERSION_MAX_LENGTH)
    language: IntakeLanguage
