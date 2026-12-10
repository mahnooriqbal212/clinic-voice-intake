"""Doctor endpoints. Every endpoint here is for doctors, and shows only the signed-in doctor's own visits.

The role check sits on the router itself. Every query also filters on the doctor's id, so another doctor's
appointment looks exactly like one that does not exist (404), never like a forbidden one.

Opening a summary, a conversation or the comparison with the AI's original is audited; so is every saved edit
and the approval. An edit or approval must name the revision the doctor read (409 otherwise).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.db.models import Appointment, AuditAction, UserRole
from app.db.session import DbSession
from app.schemas.appointments import AppointmentRange, DoctorAppointment
from app.schemas.summaries import ApprovalRequest, DoctorConversation, DoctorSummary, SummaryChanges, SummaryEdit
from app.security.dependencies import CurrentUser, require_role
from app.services.appointments import audit_appointment_action, get_appointment_view, list_appointment_views
from app.services.summaries import (
    OwnSummary,
    approve_summary,
    audit_conversation_viewed,
    audit_summary_action,
    compare_with_ai_draft,
    find_own_intake,
    find_own_summary,
    save_summary_edit,
    to_doctor_conversation,
    to_doctor_summary,
)

router = APIRouter(prefix="/doctor", tags=["doctor"], dependencies=[Depends(require_role(UserRole.DOCTOR))])


@router.get("/appointments")
async def list_my_appointments(
    query: Annotated[AppointmentRange, Query()], doctor: CurrentUser, db: DbSession
) -> list[DoctorAppointment]:
    """My appointments starting in the time range (at most 31 days), in time order."""
    rows = await list_appointment_views(db, query, Appointment.doctor_id == doctor.id)
    return [DoctorAppointment.model_validate(row) for row in rows]


@router.get("/appointments/{appointment_id}")
async def open_my_appointment(appointment_id: uuid.UUID, doctor: CurrentUser, db: DbSession) -> DoctorAppointment:
    """One of my appointments. Opening it is written to the audit log; another doctor's replies 404."""
    row = await get_appointment_view(db, Appointment.id == appointment_id, Appointment.doctor_id == doctor.id)
    audit_appointment_action(db, doctor, AuditAction.RECORD_VIEWED, appointment_id)
    await db.commit()
    return DoctorAppointment.model_validate(row)


async def load_own_summary(appointment_id: uuid.UUID, doctor: CurrentUser, db: DbSession) -> OwnSummary:
    """The summary of the visit in the path, when the visit is the signed-in doctor's own."""
    return await find_own_summary(db, doctor, appointment_id)


OwnSummaryInPath = Annotated[OwnSummary, Depends(load_own_summary)]


@router.get("/appointments/{appointment_id}/summary")
async def open_summary(own: OwnSummaryInPath, doctor: CurrentUser, db: DbSession) -> DoctorSummary:
    """The intake summary of one of my visits (summary_not_ready while the intake is still going)."""
    audit_summary_action(db, doctor, AuditAction.RECORD_VIEWED, own.summary)
    await db.commit()
    return to_doctor_summary(own)


@router.put("/appointments/{appointment_id}/summary")
async def edit_summary(edit: SummaryEdit, own: OwnSummaryInPath, doctor: CurrentUser, db: DbSession) -> DoctorSummary:
    """Save my edit of the overview and answers. A save that changes nothing is not stored or audited."""
    if await save_summary_edit(db, doctor, own.summary, edit):
        await db.commit()
    return to_doctor_summary(own)


@router.post("/appointments/{appointment_id}/summary/approve")
async def approve_my_summary(
    approval: ApprovalRequest, own: OwnSummaryInPath, doctor: CurrentUser, db: DbSession
) -> DoctorSummary:
    """Approve the summary revision I read. An approved summary can never be changed again."""
    await approve_summary(db, doctor, own.summary, approval.revision)
    await db.commit()
    return to_doctor_summary(OwnSummary(own.summary, doctor.full_name))


@router.get("/appointments/{appointment_id}/summary/changes")
async def open_summary_changes(own: OwnSummaryInPath, doctor: CurrentUser, db: DbSession) -> SummaryChanges:
    """The AI's original draft next to the current version, with the names of the parts that differ."""
    audit_summary_action(db, doctor, AuditAction.RECORD_VIEWED, own.summary)
    await db.commit()
    return compare_with_ai_draft(own.summary)


@router.get("/appointments/{appointment_id}/conversation")
async def open_conversation(appointment_id: uuid.UUID, doctor: CurrentUser, db: DbSession) -> DoctorConversation:
    """The patient's conversation for one of my visits, with spoken marks and each answer's emergency check."""
    intake = await find_own_intake(db, doctor, appointment_id)
    audit_conversation_viewed(db, doctor, intake)
    await db.commit()
    return to_doctor_conversation(intake)
