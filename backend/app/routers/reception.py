"""Reception endpoints: doctors to book, patients, appointments and intake links. Every endpoint here is for
receptionists.

The role check sits on the router itself, so no endpoint in this file can forget it. Replies carry identity
details and intake status only, never anything medical.
"""

import uuid
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Appointment, AppointmentStatus, AuditAction, Patient, User, UserRole
from app.db.session import DbSession
from app.routers.headers import NO_STORE
from app.schemas.appointments import NewAppointmentRequest, ReceptionAppointment, ReceptionAppointmentQuery
from app.schemas.intake import IntakeLinkReply
from app.schemas.patients import NewPatientRequest, PatientChanges, PatientListQuery, PatientPage, PatientView
from app.schemas.staff import DoctorOption
from app.security.dependencies import CurrentUser, require_role
from app.services.appointments import (
    change_appointment_status,
    create_appointment,
    get_appointment,
    get_appointment_view,
    list_active_doctors,
    list_appointment_views,
)
from app.services.intake_links import issue_intake_link
from app.services.patients import audit_patient_action, create_patient, find_patients, get_patient, update_patient

router = APIRouter(
    prefix="/reception", tags=["reception"], dependencies=[Depends(require_role(UserRole.RECEPTIONIST))]
)


async def load_patient(patient_id: uuid.UUID, db: DbSession) -> Patient:
    """The patient named in the URL (404 for an unknown id)."""
    return await get_patient(db, patient_id)


PatientInPath = Annotated[Patient, Depends(load_patient)]


async def load_appointment(appointment_id: uuid.UUID, db: DbSession) -> Appointment:
    """The appointment named in the URL (404 for an unknown id)."""
    return await get_appointment(db, appointment_id)


AppointmentInPath = Annotated[Appointment, Depends(load_appointment)]


async def reception_view(db: AsyncSession, appointment_id: uuid.UUID) -> ReceptionAppointment:
    """Reception's view of one appointment, read fresh from the database."""
    row = await get_appointment_view(db, Appointment.id == appointment_id)
    return ReceptionAppointment.model_validate(row)


async def move_appointment(
    appointment: Appointment, new_status: AppointmentStatus, user: User, db: AsyncSession
) -> ReceptionAppointment:
    """Change an appointment's status, save it, and reply with the updated view."""
    change_appointment_status(db, user, appointment, new_status)
    await db.commit()
    return await reception_view(db, appointment.id)


# --- doctors ---


@router.get("/doctors")
async def list_doctors(db: DbSession) -> list[DoctorOption]:
    """Doctors who can be booked, in name order."""
    return [DoctorOption.model_validate(doctor) for doctor in await list_active_doctors(db)]


# --- patients ---


@router.post("/patients", status_code=HTTPStatus.CREATED)
async def register_patient(body: NewPatientRequest, user: CurrentUser, db: DbSession) -> PatientView:
    """Register a new patient."""
    patient = await create_patient(db, user, body.full_name, body.phone, body.date_of_birth)
    await db.commit()
    return PatientView.model_validate(patient)


@router.get("/patients")
async def list_patients(query: Annotated[PatientListQuery, Query()], db: DbSession) -> PatientPage:
    """Patients in name order, optionally only those whose name contains the search text."""
    return await find_patients(db, query)


@router.get("/patients/{patient_id}")
async def open_patient(patient: PatientInPath, user: CurrentUser, db: DbSession) -> PatientView:
    """One patient's details. Opening a record is written to the audit log."""
    audit_patient_action(db, user, AuditAction.RECORD_VIEWED, patient)
    await db.commit()
    return PatientView.model_validate(patient)


@router.patch("/patients/{patient_id}")
async def correct_patient(
    patient: PatientInPath, body: PatientChanges, user: CurrentUser, db: DbSession
) -> PatientView:
    """Correct a patient's name, phone or date of birth (for example a typo). Send only what changes."""
    update_patient(db, user, patient, body.sent_fields())
    await db.commit()
    return PatientView.model_validate(patient)


# --- appointments ---


@router.post("/appointments", status_code=HTTPStatus.CREATED)
async def book_appointment(body: NewAppointmentRequest, user: CurrentUser, db: DbSession) -> ReceptionAppointment:
    """Book a visit with a doctor. A time that overlaps the doctor's other visits replies 409."""
    appointment = await create_appointment(db, user, body)
    await db.commit()
    return await reception_view(db, appointment.id)


@router.get("/appointments")
async def list_appointments(
    query: Annotated[ReceptionAppointmentQuery, Query()], db: DbSession
) -> list[ReceptionAppointment]:
    """Appointments starting in the time range (at most 31 days), in time order, optionally for one doctor."""
    conditions = [Appointment.doctor_id == query.doctor_id] if query.doctor_id else []
    rows = await list_appointment_views(db, query, *conditions)
    return [ReceptionAppointment.model_validate(row) for row in rows]


@router.post("/appointments/{appointment_id}/cancel")
async def cancel_appointment(
    appointment: AppointmentInPath, user: CurrentUser, db: DbSession
) -> ReceptionAppointment:
    """Cancel a scheduled visit. Its time becomes free for another booking."""
    return await move_appointment(appointment, AppointmentStatus.CANCELLED, user, db)


@router.post("/appointments/{appointment_id}/complete")
async def complete_appointment(
    appointment: AppointmentInPath, user: CurrentUser, db: DbSession
) -> ReceptionAppointment:
    """Mark a scheduled visit as done."""
    return await move_appointment(appointment, AppointmentStatus.COMPLETED, user, db)


# --- intake links ---


@router.post("/appointments/{appointment_id}/intake-link")
async def make_intake_link(
    appointment: AppointmentInPath, user: CurrentUser, db: DbSession, response: Response
) -> IntakeLinkReply:
    """Make the patient's intake link for a scheduled visit, or a new one that replaces the old link at once.

    The link is shown only in this reply. Answers and consent already given are kept.
    """
    reply = await issue_intake_link(db, user, appointment)
    await db.commit()
    response.headers.update(NO_STORE)
    return reply
