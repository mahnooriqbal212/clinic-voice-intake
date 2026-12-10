"""Summaries: what a doctor reads, edits and approves for one of their own visits.

Every lookup starts from the appointment and filters on the signed-in doctor's id, so another doctor's visit
gives the same 404 as one that does not exist. Only after that does a missing summary or conversation get its
own clearer 404. No model is called here: reading, editing, approving and comparing are plain code.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, Row, Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.agent.schemas import MessageSource, Speaker, TranscriptTurn, missing_fields, read_transcript
from app.db.models import Appointment, AuditAction, IntakeSession, Summary, SummaryStatus, User
from app.errors import ConflictError, ConversationNotFoundError, NotFoundError, SummaryNotReadyError
from app.schemas.summaries import (
    DoctorConversation,
    DoctorMessage,
    DoctorSummary,
    ReviewedAnswers,
    SummaryChanges,
    SummaryContent,
    SummaryEdit,
)
from app.services.appointments import APPOINTMENT_NOT_FOUND_MESSAGE
from app.services.audit import record_staff_action
from app.services.intake_links import INTAKE_TARGET

SUMMARY_APPROVED_MESSAGE = "This summary is already approved and cannot be changed."
CHANGED_ELSEWHERE_MESSAGE = "This summary was changed in another window. Please reload it and try again."
SUMMARY_TARGET = "summary"  # target_type of audit entries about a summary
OVERVIEW_FIELD = "overview"

Approver = aliased(User, name="approver")


@dataclass(frozen=True, slots=True)
class OwnSummary:
    """A summary of the doctor's own visit, with the name of the doctor who approved it (if anyone has)."""

    summary: Summary
    approved_by_name: str | None


# --- finding the doctor's own records ---


def own_appointment(doctor: User, appointment_id: uuid.UUID) -> tuple[ColumnElement[bool], ...]:
    """Conditions that match the appointment only when it belongs to this doctor."""
    return Appointment.id == appointment_id, Appointment.doctor_id == doctor.id


async def one_own_row(db: AsyncSession, statement: Select[Any]) -> Row[Any]:
    """The single row of a doctor's own-appointment query, or the same 404 as an unknown appointment."""
    row = (await db.execute(statement)).one_or_none()
    if row is None:
        raise NotFoundError(APPOINTMENT_NOT_FOUND_MESSAGE)
    return row


async def find_own_summary(db: AsyncSession, doctor: User, appointment_id: uuid.UUID) -> OwnSummary:
    """The summary of one of the doctor's visits (404 if the visit is not theirs, summary_not_ready if none yet)."""
    statement = (
        select(Summary, Approver.full_name)
        .select_from(Appointment)
        .outerjoin(IntakeSession, IntakeSession.appointment_id == Appointment.id)
        .outerjoin(Summary, Summary.intake_session_id == IntakeSession.id)
        .outerjoin(Approver, Approver.id == Summary.approved_by_id)
        .where(*own_appointment(doctor, appointment_id))
    )
    summary, approved_by_name = await one_own_row(db, statement)
    if summary is None:
        raise SummaryNotReadyError()
    return OwnSummary(summary, approved_by_name)


async def find_own_intake(db: AsyncSession, doctor: User, appointment_id: uuid.UUID) -> IntakeSession:
    """The intake of one of the doctor's visits, when it holds a conversation (404 otherwise)."""
    statement = (
        select(IntakeSession)
        .select_from(Appointment)
        .outerjoin(IntakeSession, IntakeSession.appointment_id == Appointment.id)
        .where(*own_appointment(doctor, appointment_id))
    )
    intake = (await one_own_row(db, statement))[0]
    if intake is None or not intake.transcript:
        raise ConversationNotFoundError()
    return intake


# --- reading ---


def read_content(summary: Summary) -> SummaryContent:
    return SummaryContent.from_stored(summary.content)


def to_doctor_summary(own: OwnSummary) -> DoctorSummary:
    summary = own.summary
    return DoctorSummary(
        **dict(read_content(summary)),
        status=summary.status,
        revision=summary.revision,
        ai_model=summary.ai_model,
        approved_at=summary.approved_at,
        approved_by_name=own.approved_by_name,
    )


def to_doctor_message(turn: TranscriptTurn) -> DoctorMessage:
    """One turn for the doctor. A patient turn saved without a source was typed."""
    is_patient = turn.role is Speaker.PATIENT
    return DoctorMessage(
        role=turn.role,
        text=turn.text,
        at=turn.at,
        check=turn.check,
        source=(turn.source or MessageSource.TYPED) if is_patient else None,
    )


def to_doctor_conversation(intake: IntakeSession) -> DoctorConversation:
    return DoctorConversation(
        intake_status=intake.effective_status,
        language=intake.language,
        messages=[to_doctor_message(turn) for turn in read_transcript(intake.transcript)],
    )


def audit_summary_action(db: AsyncSession, doctor: User, action: AuditAction, summary: Summary) -> None:
    record_staff_action(db, doctor, action, target_type=SUMMARY_TARGET, target_id=summary.id)


def audit_conversation_viewed(db: AsyncSession, doctor: User, intake: IntakeSession) -> None:
    record_staff_action(db, doctor, AuditAction.RECORD_VIEWED, target_type=INTAKE_TARGET, target_id=intake.id)


# --- editing and approving ---


def ensure_still_draft(summary: Summary, revision: int) -> None:
    """Refuse a change to an approved summary, or one made from an older copy than the stored one (409)."""
    if summary.status is SummaryStatus.APPROVED:
        raise ConflictError(SUMMARY_APPROVED_MESSAGE)
    if summary.revision != revision:
        raise ConflictError(CHANGED_ELSEWHERE_MESSAGE)


def edited_content(current: SummaryContent, edit: SummaryEdit) -> SummaryContent:
    """The current content with the doctor's overview and answers. Code keeps its facts and works out the
    unanswered list again, so a field the doctor filled in drops off it."""
    return current.model_copy(
        update={"overview": edit.overview, "answers": edit.answers, "unanswered": missing_fields(edit.answers)}
    )


async def save_summary_edit(db: AsyncSession, doctor: User, summary: Summary, edit: SummaryEdit) -> bool:
    """Save the doctor's edit and audit it. Returns False, saving and auditing nothing, when nothing changed.

    The flush runs "UPDATE ... WHERE revision = :old": if another window saved in between, the error handler
    turns SQLAlchemy's StaleDataError into a 409. The caller commits.
    """
    ensure_still_draft(summary, edit.revision)
    current = read_content(summary)
    updated = edited_content(current, edit)
    if updated == current:
        return False
    summary.content = updated.to_json()
    await db.flush()
    audit_summary_action(db, doctor, AuditAction.RECORD_EDITED, summary)
    return True


async def approve_summary(
    db: AsyncSession, doctor: User, summary: Summary, revision: int, now: datetime | None = None
) -> None:
    """Approve the revision the doctor read and audit it. After this the database refuses any change.
    The caller commits."""
    ensure_still_draft(summary, revision)
    summary.status = SummaryStatus.APPROVED
    summary.approved_by_id = doctor.id
    summary.approved_at = now or datetime.now(UTC)
    await db.flush()
    audit_summary_action(db, doctor, AuditAction.SUMMARY_APPROVED, summary)


# --- comparing the AI's original with the current version ---


def changed_fields(original: SummaryContent, current: SummaryContent) -> list[str]:
    """The parts that differ: "overview" first, then answer fields in display order."""
    changed = [OVERVIEW_FIELD] if original.overview != current.overview else []
    changed += [
        field
        for field in ReviewedAnswers.model_fields
        if getattr(original.answers, field) != getattr(current.answers, field)
    ]
    return changed


def compare_with_ai_draft(summary: Summary) -> SummaryChanges:
    original = SummaryContent.from_stored(summary.ai_draft)
    current = read_content(summary)
    return SummaryChanges(
        ai_model=summary.ai_model,
        ai_draft=original,
        current=current,
        changed_fields=changed_fields(original, current),
    )
