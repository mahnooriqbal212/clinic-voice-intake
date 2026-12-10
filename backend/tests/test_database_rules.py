"""The database itself refuses unsafe data. Runs against the real clinic_test Postgres database."""

from datetime import timedelta

import pytest
from psycopg import errors
from sqlalchemy import text

from sqlalchemy.orm.exc import StaleDataError

from app.db.ddl import APPROVED_SUMMARY_LOCK_NAME, DOCTOR_CHECK_NAME
from app.db.models import AppointmentStatus, IntakeStatus, SummaryStatus, UserRole
from tests.db_rows import (
    VISIT_START,
    add_appointment,
    add_approved_summary,
    add_intake,
    add_patient,
    add_summary,
    add_user,
    add_visit,
    refused,
)

pytestmark = pytest.mark.anyio


# --- The appointment's doctor must be an active doctor ---


async def test_appointment_with_an_active_doctor_is_saved(db):
    _, _, appointment = await add_visit(db)
    assert appointment.status == AppointmentStatus.SCHEDULED


@pytest.mark.parametrize(
    ("role", "is_active"), [(UserRole.RECEPTIONIST, True), (UserRole.ADMIN, True), (UserRole.DOCTOR, False)]
)
async def test_only_an_active_doctor_can_be_the_appointment_doctor(db, role, is_active):
    receptionist = await add_user(db, UserRole.RECEPTIONIST)
    patient = await add_patient(db, created_by=receptionist)
    not_allowed = await add_user(db, role, is_active)
    error = await refused(db, lambda: add_appointment(db, patient, not_allowed))
    assert isinstance(error, errors.CheckViolation)
    assert error.diag.constraint_name == DOCTOR_CHECK_NAME


async def test_doctor_cannot_be_changed_to_a_receptionist(db):
    _, _, appointment = await add_visit(db)
    receptionist = await add_user(db, UserRole.RECEPTIONIST)
    error = await refused(
        db,
        lambda: db.execute(
            text("UPDATE appointments SET doctor_id = :user WHERE id = :id"),
            {"user": receptionist.id, "id": appointment.id},
        ),
    )
    assert error.diag.constraint_name == DOCTOR_CHECK_NAME


async def test_old_appointments_stay_valid_after_the_doctor_is_disabled(db):
    doctor, _, appointment = await add_visit(db)
    await db.execute(text("UPDATE users SET is_active = false WHERE id = :id"), {"id": doctor.id})
    await db.execute(text("UPDATE appointments SET status = 'completed' WHERE id = :id"), {"id": appointment.id})


# --- A doctor can never be double-booked ---


async def test_overlapping_appointment_for_the_same_doctor_is_refused(db):
    doctor, patient, _ = await add_visit(db)  # 10:00-10:15
    error = await refused(db, lambda: add_appointment(db, patient, doctor, VISIT_START + timedelta(minutes=10)))
    assert isinstance(error, errors.ExclusionViolation)


async def test_back_to_back_appointments_are_allowed(db):
    doctor, patient, _ = await add_visit(db)  # 10:00-10:15
    await add_appointment(db, patient, doctor, VISIT_START + timedelta(minutes=15))  # 10:15-10:30


async def test_cancelled_appointments_free_their_time(db):
    doctor, patient, appointment = await add_visit(db)
    appointment.status = AppointmentStatus.CANCELLED
    await db.flush()
    await add_appointment(db, patient, doctor, VISIT_START)


async def test_other_doctors_can_see_patients_at_the_same_time(db):
    _, patient, _ = await add_visit(db)
    await add_appointment(db, patient, await add_user(db), VISIT_START)


@pytest.mark.parametrize("minutes", [0, -15, 241])
async def test_appointment_length_must_be_positive_and_within_limit(db, minutes):
    doctor = await add_user(db)
    patient = await add_patient(db, created_by=doctor)
    error = await refused(db, lambda: add_appointment(db, patient, doctor, minutes=minutes))
    assert isinstance(error, errors.CheckViolation)


# --- Intake: consent first, and only a hash of the link token ---


async def test_intake_cannot_start_without_consent(db):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    error = await refused(
        db, lambda: db.execute(text("UPDATE intake_sessions SET status = 'in_progress' WHERE id = :id"), {"id": intake.id})
    )
    assert "consent_before_start" in error.diag.constraint_name


async def test_consent_time_needs_a_consent_version(db):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    error = await refused(
        db, lambda: db.execute(text("UPDATE intake_sessions SET consent_given_at = now() WHERE id = :id"), {"id": intake.id})
    )
    assert "consent_version_with_consent" in error.diag.constraint_name


async def test_consent_version_needs_a_consent_time(db):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    error = await refused(
        db, lambda: db.execute(text("UPDATE intake_sessions SET consent_version = 'v1' WHERE id = :id"), {"id": intake.id})
    )
    assert "consent_version_with_consent" in error.diag.constraint_name


async def test_intake_with_consent_and_a_supported_language_is_saved(db):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    await db.execute(
        text(
            "UPDATE intake_sessions SET consent_given_at = now(), consent_version = 'v1', language = 'ur-roman', "
            "status = 'withdrawn' WHERE id = :id"
        ),
        {"id": intake.id},
    )
    await db.refresh(intake)
    assert (intake.status, intake.language) == (IntakeStatus.WITHDRAWN, "ur-roman")


async def test_an_unsupported_language_is_refused(db):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    error = await refused(
        db, lambda: db.execute(text("UPDATE intake_sessions SET language = 'fr' WHERE id = :id"), {"id": intake.id})
    )
    assert "language_is_supported" in error.diag.constraint_name


async def test_withdrawn_needs_consent(db):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    error = await refused(
        db, lambda: db.execute(text("UPDATE intake_sessions SET status = 'withdrawn' WHERE id = :id"), {"id": intake.id})
    )
    assert "consent_before_start" in error.diag.constraint_name


CONSENTED_AND_WITHDRAWN = (
    "UPDATE intake_sessions SET consent_given_at = now(), consent_version = 'v1', status = 'withdrawn'"
)


@pytest.mark.parametrize("column", ["transcript", "agent_state"])
async def test_a_withdrawn_intake_cannot_keep_answers(db, column):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    statement = text(f"{CONSENTED_AND_WITHDRAWN}, {column} = 'still-here' WHERE id = :id")
    error = await refused(db, lambda: db.execute(statement, {"id": intake.id}))
    assert "withdrawn_has_no_answers" in error.diag.constraint_name


async def test_an_open_intake_may_hold_answers_and_an_emergency_time(db):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    intake.agent_state = {"answers": {"chief_complaint": "sar dard"}}
    intake.emergency_detected_at = VISIT_START
    await db.flush()
    await db.refresh(intake)
    assert intake.agent_state == {"answers": {"chief_complaint": "sar dard"}}
    stored = await db.scalar(text("SELECT agent_state FROM intake_sessions WHERE id = :id"), {"id": intake.id})
    assert "sar dard" not in stored  # encrypted in the database


async def test_a_raw_token_can_never_be_stored(db):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    error = await refused(
        db,
        lambda: db.execute(
            text("UPDATE intake_sessions SET token_hash = :raw WHERE id = :id"),
            {"raw": "Xy3_-abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJKLMNOPQRSTUV"[:64], "id": intake.id},
        ),
    )
    assert "token_hash_is_sha256_hex" in error.diag.constraint_name


async def test_two_intakes_cannot_share_a_token(db):
    doctor, patient, first = await add_visit(db)
    second = await add_appointment(db, patient, doctor, VISIT_START + timedelta(hours=1))
    first_intake = await add_intake(db, first)
    second_intake = await add_intake(db, second)
    error = await refused(
        db,
        lambda: db.execute(
            text("UPDATE intake_sessions SET token_hash = :hash WHERE id = :id"),
            {"hash": first_intake.token_hash, "id": second_intake.id},
        ),
    )
    assert isinstance(error, errors.UniqueViolation)


# --- Summary: AI draft frozen, approval needs a doctor ---


async def test_doctor_can_edit_and_approve_while_ai_draft_stays(db):
    doctor, _, appointment = await add_visit(db)
    summary = await add_summary(db, await add_intake(db, appointment))
    summary.content = {**summary.content, "duration": "3 days"}
    summary.status = SummaryStatus.APPROVED
    summary.approved_by_id = doctor.id
    summary.approved_at = VISIT_START
    await db.flush()
    assert summary.ai_draft["duration"] == "2 days"


@pytest.mark.parametrize("column", ["ai_draft", "ai_model"])
async def test_ai_draft_and_model_can_never_change(db, column):
    _, _, appointment = await add_visit(db)
    summary = await add_summary(db, await add_intake(db, appointment))
    error = await refused(
        db, lambda: db.execute(text(f"UPDATE summaries SET {column} = 'changed' WHERE id = :id"), {"id": summary.id})
    )
    assert isinstance(error, errors.RaiseException)


async def test_summary_cannot_be_approved_without_a_doctor(db):
    _, _, appointment = await add_visit(db)
    summary = await add_summary(db, await add_intake(db, appointment))
    error = await refused(
        db, lambda: db.execute(text("UPDATE summaries SET status = 'approved' WHERE id = :id"), {"id": summary.id})
    )
    assert "approval_has_doctor_and_time" in error.diag.constraint_name


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE summaries SET content = 'changed' WHERE id = :id",
        "UPDATE summaries SET status = 'draft', approved_by_id = NULL, approved_at = NULL WHERE id = :id",
        "DELETE FROM summaries WHERE id = :id",
    ],
)
async def test_an_approved_summary_can_never_change_or_be_removed(db, statement):
    summary = await add_approved_summary(db)
    error = await refused(db, lambda: db.execute(text(statement), {"id": summary.id}))
    assert isinstance(error, errors.CheckViolation)
    assert error.diag.constraint_name == APPROVED_SUMMARY_LOCK_NAME


async def test_a_draft_summary_can_still_be_removed(db):
    _, _, appointment = await add_visit(db)
    summary = await add_summary(db, await add_intake(db, appointment))
    result = await db.execute(text("DELETE FROM summaries WHERE id = :id"), {"id": summary.id})
    assert result.rowcount == 1


async def test_every_saved_change_raises_the_revision(db):
    _, _, appointment = await add_visit(db)
    summary = await add_summary(db, await add_intake(db, appointment))
    assert summary.revision == 1
    summary.content = {**summary.content, "duration": "3 days"}
    await db.flush()
    assert summary.revision == 2


async def test_a_save_from_an_old_copy_is_refused(db):
    _, _, appointment = await add_visit(db)
    summary = await add_summary(db, await add_intake(db, appointment))
    # Another window saves first: the stored revision moves on while this copy still holds revision 1
    await db.execute(text("UPDATE summaries SET revision = revision + 1 WHERE id = :id"), {"id": summary.id})
    summary.content = {**summary.content, "duration": "3 days"}
    with pytest.raises(StaleDataError):
        async with db.begin_nested():
            await db.flush()


# --- Audit log: rows are only ever added ---


async def add_audit_entry(db) -> None:
    await db.execute(text("INSERT INTO audit_logs (actor_role, action) VALUES ('system', 'logout')"))


@pytest.mark.parametrize(
    "statement", ["UPDATE audit_logs SET action = 'login_failed'", "DELETE FROM audit_logs", "TRUNCATE audit_logs"]
)
async def test_audit_log_entries_can_never_be_changed_or_removed(db, statement):
    await add_audit_entry(db)
    error = await refused(db, lambda: db.execute(text(statement)))
    assert isinstance(error, errors.RaiseException)
    assert "append-only" in str(error)
