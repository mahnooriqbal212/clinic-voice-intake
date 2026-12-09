"""Patients: registering, searching, opening and correcting them. Used by reception.

Phone and date of birth are encrypted columns, so searching and sorting use the readable full_name only.
"""

import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditAction, Patient, User
from app.errors import NotFoundError
from app.schemas.patients import PatientListQuery, PatientPage, PatientView
from app.services.audit import record_staff_action

PATIENT_TARGET = "patient"  # target_type of audit entries about a patient
PATIENT_NOT_FOUND_MESSAGE = "We could not find that patient."


def audit_patient_action(db: AsyncSession, user: User, action: AuditAction, patient: Patient) -> None:
    """Add an audit entry for something a staff member did to a patient record."""
    record_staff_action(db, user, action, target_type=PATIENT_TARGET, target_id=patient.id)


async def create_patient(db: AsyncSession, user: User, full_name: str, phone: str, date_of_birth: date) -> Patient:
    """Register a patient and audit it. The caller commits."""
    patient = Patient(full_name=full_name, phone=phone, date_of_birth=date_of_birth, created_by_id=user.id)
    db.add(patient)
    await db.flush()  # gives the patient its id and created_at
    audit_patient_action(db, user, AuditAction.RECORD_CREATED, patient)
    return patient


async def get_patient(db: AsyncSession, patient_id: uuid.UUID) -> Patient:
    """The patient with this id, or 404."""
    patient = await db.get(Patient, patient_id)
    if patient is None:
        raise NotFoundError(PATIENT_NOT_FOUND_MESSAGE)
    return patient


async def find_patients(db: AsyncSession, query: PatientListQuery) -> PatientPage:
    """One page of patients in name order, optionally only those whose name contains the search text.

    One extra row is fetched only to learn whether another page exists; it is not returned.
    """
    statement = select(Patient).order_by(Patient.full_name, Patient.id).offset(query.offset).limit(query.limit + 1)
    if query.search is not None:
        # autoescape: a typed % or _ is matched literally instead of acting as a wildcard
        statement = statement.where(Patient.full_name.icontains(query.search, autoescape=True))
    patients = list(await db.scalars(statement))
    has_more = len(patients) > query.limit
    return PatientPage(
        items=[PatientView.model_validate(patient) for patient in patients[: query.limit]],
        next_offset=query.offset + query.limit if has_more else None,
    )


def update_patient(db: AsyncSession, user: User, patient: Patient, changes: dict[str, object]) -> None:
    """Apply the fields that really differ, and audit the edit. Nothing changes: nothing is written.

    Unchanged fields are left alone on purpose: re-saving an encrypted value would rewrite it for nothing.
    """
    changed = {name: value for name, value in changes.items() if getattr(patient, name) != value}
    for name, value in changed.items():
        setattr(patient, name, value)
    if changed:
        audit_patient_action(db, user, AuditAction.RECORD_EDITED, patient)
