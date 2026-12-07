"""Appointment rules checked in Python, so users get a clear message before the database refuses."""

import uuid
from datetime import datetime, timedelta

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import User, UserRole
from app.db.models.appointment import MAX_APPOINTMENT_MINUTES
from app.errors import BadRequestError

CHOOSE_A_DOCTOR = "Please choose a doctor."


async def ensure_active_doctor(db: AsyncSession, doctor_id: uuid.UUID) -> None:
    """Refuse unless doctor_id belongs to an active doctor. The database trigger checks the same rule."""
    is_active_doctor = await db.scalar(
        select(exists().where(User.id == doctor_id, User.role == UserRole.DOCTOR, User.is_active))
    )
    if not is_active_doctor:
        raise BadRequestError(CHOOSE_A_DOCTOR)


def calculate_end_time(scheduled_at: datetime, duration_minutes: int | None = None) -> datetime:
    """Work out when a visit ends. Without a length, the clinic's default length is used."""
    minutes = duration_minutes or get_settings().appointment_default_minutes
    if not 0 < minutes <= MAX_APPOINTMENT_MINUTES:
        raise BadRequestError(f"An appointment must last between 1 and {MAX_APPOINTMENT_MINUTES} minutes.")
    return scheduled_at + timedelta(minutes=minutes)
