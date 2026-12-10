"""What a patient can do with their own intake: see it, accept the consent, and withdraw it.

Patient actions are audited with actor_role "patient" and no user id, and never with any medical text.
Consent and withdrawal lock the intake row first (SELECT ... FOR UPDATE), so two clicks at the same moment
cannot both act: the second one waits, then sees the first one's result.
"""

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.schemas import SavedState, dump_state, dump_transcript
from app.agent.texts import greeting_turn
from app.db.models import ActorRole, AuditAction, IntakeLanguage, IntakeSession, IntakeStatus
from app.errors import ConflictError
from app.schemas.intake import ConsentRequest, PatientSession
from app.security.patient_access import PatientIntake
from app.services.audit import record_audit
from app.services.consent import CONSENT_TEXTS, CONSENT_VERSION
from app.services.intake_links import INTAKE_TARGET

CONSENT_CHANGED_MESSAGE = "The consent text has changed. Please read it again before accepting."


def build_session(patient: PatientIntake) -> PatientSession:
    """The patient's view of their own intake."""
    intake = patient.intake
    return PatientSession(
        status=intake.effective_status,
        consent_needed=intake.consent_given_at is None,
        language=IntakeLanguage(intake.language) if intake.language else None,
        link_expires_at=intake.token_expires_at,
        visit_starts_at=patient.appointment.scheduled_at,
        doctor_name=patient.doctor_name,
        consent_version=CONSENT_VERSION,
        consent_texts=CONSENT_TEXTS,
    )


def audit_patient_action(db: AsyncSession, action: AuditAction, intake: IntakeSession) -> None:
    """Add an audit entry for something a patient did with their intake."""
    record_audit(db, action, ActorRole.PATIENT, target_type=INTAKE_TARGET, target_id=intake.id)


async def lock_intake(db: AsyncSession, intake: IntakeSession) -> None:
    """Reload the intake and lock its row until the transaction ends."""
    await db.refresh(intake, with_for_update=True)


def start_conversation(intake: IntakeSession, language: IntakeLanguage, now: datetime) -> None:
    """The transcript starts with the greeting, and the assistant starts with empty notes."""
    intake.transcript = dump_transcript([greeting_turn(language, now)])
    intake.agent_state = dump_state(SavedState())


async def give_consent(db: AsyncSession, intake: IntakeSession, request: ConsentRequest) -> None:
    """Record consent with its time, wording version and language, and start the intake with the greeting.
    The caller commits.

    Accepting again changes nothing and writes no second audit entry, so a double click or refresh is harmless.
    """
    if request.consent_version != CONSENT_VERSION:
        raise ConflictError(CONSENT_CHANGED_MESSAGE)
    await lock_intake(db, intake)
    if intake.consent_given_at is not None:
        return
    now = datetime.now(UTC)
    intake.consent_given_at = now
    intake.consent_version = request.consent_version
    intake.language = request.language
    intake.status = IntakeStatus.IN_PROGRESS
    start_conversation(intake, request.language, now)
    audit_patient_action(db, AuditAction.CONSENT_GIVEN, intake)


async def withdraw_consent(db: AsyncSession, intake: IntakeSession) -> None:
    """Close the intake for good and remove the patient's answers and the assistant's notes. The link stops
    working. The caller commits.

    The consent time stays: the database requires it for a withdrawn intake, and it shows consent was once given.
    """
    await lock_intake(db, intake)
    if intake.status is IntakeStatus.WITHDRAWN:
        return
    intake.status = IntakeStatus.WITHDRAWN
    intake.transcript = None
    intake.agent_state = None
    audit_patient_action(db, AuditAction.CONSENT_WITHDRAWN, intake)
