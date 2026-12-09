"""Patient intake links: reception makes a link for a scheduled visit, or replaces it with a new one.

The link carries a random token; the database keeps only its hash. Replacing a link stores a new hash, so the
old link stops working at once, while consent and answers already given are kept.
"""

from datetime import UTC, datetime
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Appointment, AppointmentStatus, AuditAction, IntakeSession, IntakeStatus, User
from app.errors import ConflictError
from app.schemas.intake import IntakeLinkReply
from app.security.patient_tokens import intake_link_expiry, new_intake_token
from app.services.audit import record_staff_action

PATIENT_PAGE_PATH = "/patient_intake"  # the patient page of the Streamlit app
TOKEN_QUERY_PARAMETER = "t"
INTAKE_TARGET = "intake_session"  # target_type of audit entries about an intake

NOT_SCHEDULED_MESSAGE = "Intake links can only be made for scheduled visits."
# Intakes that can never get a new link, and the reason reception sees
CLOSED_INTAKE_MESSAGES: dict[IntakeStatus, str] = {
    IntakeStatus.COMPLETED: "This patient has already finished their answers.",
    IntakeStatus.WITHDRAWN: "This patient withdrew their consent, so this visit cannot get a new link.",
}


def intake_link_url(token: str) -> str:
    """The full link the patient opens, for example https://clinic.example/patient_intake?t=<token>."""
    query = urlencode({TOKEN_QUERY_PARAMETER: token})
    return f"{get_settings().frontend_origin}{PATIENT_PAGE_PATH}?{query}"


async def find_intake(db: AsyncSession, appointment: Appointment) -> IntakeSession | None:
    """The appointment's intake, if a link was ever made for it."""
    return await db.scalar(select(IntakeSession).where(IntakeSession.appointment_id == appointment.id))


def ensure_link_allowed(appointment: Appointment, intake: IntakeSession | None) -> None:
    """Refuse (409) a link for a visit that is not scheduled, or for an intake that is closed for good."""
    if appointment.status is not AppointmentStatus.SCHEDULED:
        raise ConflictError(NOT_SCHEDULED_MESSAGE)
    if intake is not None and intake.status in CLOSED_INTAKE_MESSAGES:
        raise ConflictError(CLOSED_INTAKE_MESSAGES[intake.status])


def reopened_status(intake: IntakeSession) -> IntakeStatus:
    """The status an intake gets back with a fresh link: in progress if consent was given, otherwise pending."""
    return IntakeStatus.IN_PROGRESS if intake.consent_given_at else IntakeStatus.PENDING


def replace_token(intake: IntakeSession, token_hash: str, expires_at: datetime) -> None:
    """Point the intake at a new token. A stored "expired" status opens again."""
    intake.token_hash = token_hash
    intake.token_expires_at = expires_at
    if intake.status is IntakeStatus.EXPIRED:
        intake.status = reopened_status(intake)


async def issue_intake_link(db: AsyncSession, user: User, appointment: Appointment) -> IntakeLinkReply:
    """Make the visit's intake link, or replace the existing one, and audit it. The caller commits.

    The token appears only in the returned link: it is never stored, logged or audited.
    """
    intake = await find_intake(db, appointment)
    ensure_link_allowed(appointment, intake)
    token, token_hash = new_intake_token()
    expires_at = intake_link_expiry(datetime.now(UTC))
    if intake is None:
        intake = IntakeSession(appointment_id=appointment.id, token_hash=token_hash, token_expires_at=expires_at)
        db.add(intake)
        action = AuditAction.INTAKE_LINK_CREATED
    else:
        replace_token(intake, token_hash, expires_at)
        action = AuditAction.INTAKE_LINK_REPLACED
    await db.flush()
    record_staff_action(db, user, action, target_type=INTAKE_TARGET, target_id=intake.id)
    return IntakeLinkReply(link=intake_link_url(token), expires_at=expires_at, intake_status=intake.status)
