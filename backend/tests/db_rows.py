"""Small helpers that add synthetic rows to the test database."""

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Appointment,
    AppointmentStatus,
    AuditLog,
    IntakeSession,
    IntakeStatus,
    Patient,
    Summary,
    SummaryStatus,
    User,
    UserRole,
)
from app.security.passwords import hash_password
from app.security.patient_tokens import new_intake_token

VISIT_START = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
AI_DRAFT = {"chief_complaint": "Headache", "duration": "2 days"}
LINK_LIFETIME = timedelta(hours=24)


async def add_user(
    db: AsyncSession, role: UserRole = UserRole.DOCTOR, is_active: bool = True, password: str | None = None
) -> User:
    """A staff member. Pass a password only when the test logs in (hashing takes time)."""
    user = User(
        email=f"{uuid.uuid4().hex[:8]}@clinic.test",
        password_hash=hash_password(password) if password else "not-a-real-hash",
        full_name="Synthetic Staff",
        role=role,
        is_active=is_active,
    )
    db.add(user)
    await db.flush()
    return user


async def add_patient(db: AsyncSession, created_by: User) -> Patient:
    patient = Patient(
        full_name="Ayesha Khan", phone="0300-1234567", date_of_birth=date(1990, 5, 14), created_by_id=created_by.id
    )
    db.add(patient)
    await db.flush()
    return patient


async def add_appointment(
    db: AsyncSession,
    patient: Patient,
    doctor: User,
    start: datetime = VISIT_START,
    minutes: int = 15,
    status: AppointmentStatus = AppointmentStatus.SCHEDULED,
) -> Appointment:
    appointment = Appointment(
        patient_id=patient.id,
        doctor_id=doctor.id,
        scheduled_at=start,
        ends_at=start + timedelta(minutes=minutes),
        status=status,
    )
    db.add(appointment)
    await db.flush()
    return appointment


async def add_intake(
    db: AsyncSession, appointment: Appointment, token_hash: str | None = None, expires_in: timedelta = LINK_LIFETIME
) -> IntakeSession:
    """An intake whose link expires a set time from now (a negative time gives an already expired link)."""
    intake = IntakeSession(
        appointment_id=appointment.id,
        token_hash=token_hash or new_intake_token().token_hash,
        token_expires_at=datetime.now(UTC) + expires_in,
    )
    db.add(intake)
    await db.flush()
    return intake


async def add_finished_intake(
    db: AsyncSession, appointment: Appointment, transcript: list[dict], emergency_at: datetime | None = None
) -> IntakeSession:
    """An intake the patient consented to and completed, holding the given conversation."""
    intake = await add_intake(db, appointment)
    intake.status = IntakeStatus.COMPLETED
    intake.consent_given_at = VISIT_START - timedelta(minutes=30)
    intake.consent_version = "v1"
    intake.language = "en"
    intake.completed_at = VISIT_START - timedelta(minutes=5)
    intake.transcript = transcript
    intake.emergency_detected_at = emergency_at
    await db.flush()
    return intake


async def add_patient_link(
    db: AsyncSession, expires_in: timedelta = LINK_LIFETIME, start: datetime = VISIT_START
) -> tuple[IntakeSession, str]:
    """A visit with an intake, and the raw token of its working link (only the hash is stored)."""
    doctor = await add_user(db)
    patient = await add_patient(db, created_by=doctor)
    appointment = await add_appointment(db, patient, doctor, start=start)
    token, token_hash = new_intake_token()
    return await add_intake(db, appointment, token_hash=token_hash, expires_in=expires_in), token


async def add_summary(db: AsyncSession, intake: IntakeSession, draft: dict | None = None) -> Summary:
    summary = Summary.from_ai_draft(intake.id, draft or AI_DRAFT, ai_model="test-model")
    db.add(summary)
    await db.flush()
    return summary


async def add_approved_summary(db: AsyncSession) -> Summary:
    """A visit whose summary its doctor has approved."""
    doctor, _, appointment = await add_visit(db)
    summary = await add_summary(db, await add_intake(db, appointment))
    summary.status = SummaryStatus.APPROVED
    summary.approved_by_id = doctor.id
    summary.approved_at = VISIT_START
    await db.flush()
    return summary


async def add_visit(db: AsyncSession) -> tuple[User, Patient, Appointment]:
    """An active doctor, a patient and one appointment between them."""
    doctor = await add_user(db)
    patient = await add_patient(db, created_by=doctor)
    return doctor, patient, await add_appointment(db, patient, doctor)


async def database_error(db: AsyncSession, action: Callable[[], Awaitable[object]]) -> DBAPIError:
    """Run a database action that must be refused; undo it and return SQLAlchemy's error."""
    with pytest.raises(DBAPIError) as caught:
        async with db.begin_nested():  # a savepoint, so the test can continue after the refusal
            await action()
    return caught.value


async def refused(db: AsyncSession, action: Callable[[], Awaitable[object]]) -> Exception:
    """Run a database action that must be refused; undo it and return Postgres's own error."""
    return (await database_error(db, action)).orig


async def audit_entries(db: AsyncSession) -> list[AuditLog]:
    """Every audit entry written during this test, oldest first (each test starts with an empty table)."""
    return list(await db.scalars(select(AuditLog).order_by(AuditLog.id)))
