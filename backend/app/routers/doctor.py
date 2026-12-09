"""Doctor endpoints. Every endpoint here is for doctors, and shows only the signed-in doctor's own visits.

The role check sits on the router itself. Every query also filters on the doctor's id, so another doctor's
appointment looks exactly like one that does not exist (404), never like a forbidden one.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.db.models import Appointment, AuditAction, UserRole
from app.db.session import DbSession
from app.schemas.appointments import AppointmentRange, DoctorAppointment
from app.security.dependencies import CurrentUser, require_role
from app.services.appointments import audit_appointment_action, get_appointment_view, list_appointment_views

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
