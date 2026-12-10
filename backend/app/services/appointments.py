"""Appointments: booking, listing, opening and status changes.

Rules are checked in Python first, so users get a clear message before the database refuses. Every query here
reads the intake's status only (worked out in SQL, so an ended link shows as expired) and a yes/no "needs
attention" flag, never the intake itself, so its encrypted transcript is never loaded.
"""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Row, Select, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Appointment, AppointmentStatus, AuditAction, IntakeSession, Patient, User, UserRole
from app.db.models.appointment import MAX_APPOINTMENT_MINUTES
from app.errors import BadRequestError, ConflictError, NotFoundError
from app.schemas.appointments import AppointmentRange, NewAppointmentRequest
from app.services.audit import record_staff_action

CHOOSE_A_DOCTOR = "Please choose a doctor."
CHOOSE_A_PATIENT = "Please choose a patient."
APPOINTMENT_NOT_FOUND_MESSAGE = "We could not find that appointment."
APPOINTMENT_TARGET = "appointment"  # target_type of audit entries about an appointment

MAX_APPOINTMENT_ROWS = 500  # a list longer than this asks for a shorter range instead
TOO_MANY_APPOINTMENTS_MESSAGE = "There are too many appointments in this range. Please choose a shorter range."

# The only status changes allowed. A finished or cancelled visit stays as it is; rescheduling is cancel + book
ALLOWED_STATUS_MOVES: dict[AppointmentStatus, frozenset[AppointmentStatus]] = {
    AppointmentStatus.SCHEDULED: frozenset({AppointmentStatus.CANCELLED, AppointmentStatus.COMPLETED}),
}

# The columns every appointment view is built from (see schemas/appointments.py)
APPOINTMENT_VIEW_COLUMNS = (
    Appointment.id,
    Appointment.scheduled_at,
    Appointment.ends_at,
    Appointment.status,
    Appointment.patient_id,
    Appointment.doctor_id,
    Patient.full_name.label("patient_name"),
    Patient.date_of_birth.label("patient_date_of_birth"),
    User.full_name.label("doctor_name"),
    IntakeSession.effective_status.label("intake_status"),
    # Yes/no only: the emergency time itself (and any reason) never leaves the database
    IntakeSession.emergency_detected_at.is_not(None).label("needs_attention"),
)


async def ensure_active_doctor(db: AsyncSession, doctor_id: uuid.UUID) -> None:
    """Refuse unless doctor_id belongs to an active doctor. The database trigger checks the same rule."""
    is_active_doctor = await db.scalar(
        select(exists().where(User.id == doctor_id, User.role == UserRole.DOCTOR, User.is_active))
    )
    if not is_active_doctor:
        raise BadRequestError(CHOOSE_A_DOCTOR)


async def ensure_patient_exists(db: AsyncSession, patient_id: uuid.UUID) -> None:
    """Refuse an unknown patient id with a clear message (the foreign key would refuse it less kindly)."""
    if not await db.scalar(select(exists().where(Patient.id == patient_id))):
        raise BadRequestError(CHOOSE_A_PATIENT)


async def list_active_doctors(db: AsyncSession) -> list[User]:
    """Every doctor who can be booked, in name order."""
    statement = (
        select(User).where(User.role == UserRole.DOCTOR, User.is_active).order_by(User.full_name, User.id)
    )
    return list(await db.scalars(statement))


def calculate_end_time(scheduled_at: datetime, duration_minutes: int | None = None) -> datetime:
    """Work out when a visit ends. Without a length, the clinic's default length is used."""
    minutes = duration_minutes or get_settings().appointment_default_minutes
    if not 0 < minutes <= MAX_APPOINTMENT_MINUTES:
        raise BadRequestError(f"An appointment must last between 1 and {MAX_APPOINTMENT_MINUTES} minutes.")
    return scheduled_at + timedelta(minutes=minutes)


def audit_appointment_action(db: AsyncSession, user: User, action: AuditAction, appointment_id: uuid.UUID) -> None:
    """Add an audit entry for something a staff member did with an appointment."""
    record_staff_action(db, user, action, target_type=APPOINTMENT_TARGET, target_id=appointment_id)


async def create_appointment(db: AsyncSession, user: User, request: NewAppointmentRequest) -> Appointment:
    """Book a visit and audit it. The caller commits.

    An overlapping visit for the same doctor is refused by the database (409 through the error handler).
    """
    await ensure_patient_exists(db, request.patient_id)
    await ensure_active_doctor(db, request.doctor_id)
    appointment = Appointment(
        patient_id=request.patient_id,
        doctor_id=request.doctor_id,
        scheduled_at=request.scheduled_at,
        ends_at=calculate_end_time(request.scheduled_at, request.duration_minutes),
    )
    db.add(appointment)
    await db.flush()
    audit_appointment_action(db, user, AuditAction.RECORD_CREATED, appointment.id)
    return appointment


async def get_appointment(db: AsyncSession, appointment_id: uuid.UUID) -> Appointment:
    """The appointment with this id, or 404."""
    appointment = await db.get(Appointment, appointment_id)
    if appointment is None:
        raise NotFoundError(APPOINTMENT_NOT_FOUND_MESSAGE)
    return appointment


def change_appointment_status(
    db: AsyncSession, user: User, appointment: Appointment, new_status: AppointmentStatus
) -> None:
    """Move an appointment to a new status if ALLOWED_STATUS_MOVES permits it, and audit it (409 otherwise)."""
    if new_status not in ALLOWED_STATUS_MOVES.get(appointment.status, frozenset()):
        raise ConflictError(f"This appointment is already {appointment.status.value} and cannot be changed.")
    appointment.status = new_status
    audit_appointment_action(db, user, AuditAction.RECORD_EDITED, appointment.id)


def appointment_view_statement(*conditions: ColumnElement[bool]) -> Select[Any]:
    """SELECT the view columns of appointments matching the conditions, with patient, doctor and intake status."""
    return (
        select(*APPOINTMENT_VIEW_COLUMNS)
        .join(Patient, Patient.id == Appointment.patient_id)
        .join(User, User.id == Appointment.doctor_id)
        .outerjoin(IntakeSession, IntakeSession.appointment_id == Appointment.id)
        .where(*conditions)
    )


async def list_appointment_views(
    db: AsyncSession, time_range: AppointmentRange, *conditions: ColumnElement[bool]
) -> list[Row[Any]]:
    """Appointments starting inside the range (and matching the conditions), in time order.

    Refuses a range holding more than MAX_APPOINTMENT_ROWS, so a list is never cut short without anyone knowing.
    """
    statement = (
        appointment_view_statement(
            Appointment.scheduled_at >= time_range.start, Appointment.scheduled_at < time_range.end, *conditions
        )
        .order_by(Appointment.scheduled_at, Appointment.id)
        .limit(MAX_APPOINTMENT_ROWS + 1)
    )
    rows = list((await db.execute(statement)).all())
    if len(rows) > MAX_APPOINTMENT_ROWS:
        raise BadRequestError(TOO_MANY_APPOINTMENTS_MESSAGE)
    return rows


async def get_appointment_view(db: AsyncSession, *conditions: ColumnElement[bool]) -> Row[Any]:
    """The one appointment matching the conditions, as a view row, or 404."""
    row = (await db.execute(appointment_view_statement(*conditions))).one_or_none()
    if row is None:
        raise NotFoundError(APPOINTMENT_NOT_FOUND_MESSAGE)
    return row
