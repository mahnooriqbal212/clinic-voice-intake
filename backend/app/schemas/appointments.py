"""Appointment models for reception and doctors.

Lists are read for a time range that must carry a time zone, so "today" is worked out by the app showing it.
Both views show the intake status and a yes/no "needs attention" flag only, never the intake's content.
"""

import uuid
from datetime import date, timedelta

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.db.models import AppointmentStatus, IntakeStatus
from app.db.models.appointment import MAX_APPOINTMENT_MINUTES

MAX_RANGE_DAYS = 31
RANGE_ORDER_MESSAGE = "The start of the range must be before its end."
RANGE_TOO_LONG_MESSAGE = f"Please choose a range of at most {MAX_RANGE_DAYS} days."


class NewAppointmentRequest(BaseModel):
    """What reception sends to book a visit. Without a length, the clinic's default length is used."""

    patient_id: uuid.UUID
    doctor_id: uuid.UUID
    scheduled_at: AwareDatetime
    duration_minutes: int | None = Field(default=None, ge=1, le=MAX_APPOINTMENT_MINUTES)


class AppointmentRange(BaseModel):
    """A time range to list appointments in: from start (included) up to end (not included)."""

    model_config = ConfigDict(extra="forbid")

    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def check_range(self) -> "AppointmentRange":
        """Refuse a backwards range, and one longer than MAX_RANGE_DAYS."""
        if self.start >= self.end:
            raise ValueError(RANGE_ORDER_MESSAGE)
        if self.end - self.start > timedelta(days=MAX_RANGE_DAYS):
            raise ValueError(RANGE_TOO_LONG_MESSAGE)
        return self


class ReceptionAppointmentQuery(AppointmentRange):
    """Reception's range, optionally for one doctor only."""

    doctor_id: uuid.UUID | None = None


class AppointmentView(BaseModel):
    """What every appointment view shares. intake_status is empty while no intake link exists."""

    model_config = ConfigDict(from_attributes=True)  # built straight from a query row

    id: uuid.UUID
    scheduled_at: AwareDatetime
    ends_at: AwareDatetime
    status: AppointmentStatus
    patient_id: uuid.UUID
    patient_name: str
    intake_status: IntakeStatus | None
    needs_attention: bool  # True once the emergency check flagged an answer: please check on the patient


class ReceptionAppointment(AppointmentView):
    """An appointment as reception sees it: who, when, with which doctor, and how far the intake is."""

    doctor_id: uuid.UUID
    doctor_name: str


class DoctorAppointment(AppointmentView):
    """An appointment as its own doctor sees it. Date of birth tells patients with the same name apart."""

    patient_date_of_birth: date
