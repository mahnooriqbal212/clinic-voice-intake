"""Models for patient intake links."""

from pydantic import AwareDatetime, BaseModel

from app.db.models import IntakeStatus


class IntakeLinkReply(BaseModel):
    """A new patient link. It is shown once: only its hash is stored, so it can be replaced but never shown again."""

    link: str
    expires_at: AwareDatetime
    intake_status: IntakeStatus
