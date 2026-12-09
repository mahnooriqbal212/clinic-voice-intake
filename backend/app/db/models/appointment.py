"""Appointments. Each one links a patient to the doctor for that visit.

Database rules on this table:
- ends_at must be after scheduled_at, and a visit lasts at most MAX_APPOINTMENT_MINUTES.
- One doctor can never have two overlapping appointments (cancelled ones do not count).
- doctor_id must belong to an active doctor (checked by a trigger, see app/db/ddl.py).
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import db_enum

MAX_APPOINTMENT_MINUTES = 240
NO_OVERLAP_RULE = "ex_appointments_no_overlap"  # the API recognises this name


class AppointmentStatus(StrEnum):
    """Where an appointment stands."""

    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class Appointment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One visit. A doctor may see a patient's intake only through an appointment with that doctor."""

    __tablename__ = "appointments"
    __table_args__ = (
        # A doctor's day is read as "my appointments, in time order", so index both columns together
        Index("ix_appointments_doctor_id_scheduled_at", "doctor_id", "scheduled_at"),
        # Reception reads every doctor's appointments in a time range
        Index("ix_appointments_scheduled_at", "scheduled_at"),
        CheckConstraint("ends_at > scheduled_at", name="ends_after_start"),
        CheckConstraint(
            f"ends_at - scheduled_at <= interval '{MAX_APPOINTMENT_MINUTES} minutes'",
            name="length_within_limit",
        ),
        # Same doctor + overlapping time range is refused. '[)' means the end minute is free,
        # so 10:00-10:15 and 10:15-10:30 can sit back to back
        ExcludeConstraint(
            ("doctor_id", "="),
            (text("tstzrange(scheduled_at, ends_at, '[)')"), "&&"),
            name=NO_OVERLAP_RULE,
            using="gist",
            where=text(f"status <> '{AppointmentStatus.CANCELLED.value}'"),
        ),
    )

    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id", ondelete="RESTRICT"), index=True)
    doctor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    scheduled_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    status: Mapped[AppointmentStatus] = mapped_column(
        db_enum(AppointmentStatus, "appointment_status"),
        default=AppointmentStatus.SCHEDULED,
        server_default=AppointmentStatus.SCHEDULED.value,
    )
