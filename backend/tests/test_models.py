"""Tests for the table definitions as a whole: encryption, foreign keys and database rules."""

from sqlalchemy import CheckConstraint, String, Text
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ExcludeConstraint

import app.db.models  # noqa: F401  (registers every table)
from app.db.base import Base
from app.db.models import ActorRole, Appointment, AuditAction, AuditLog, UserRole
from app.db.types import EncryptedValue

TABLES = Base.metadata.tables
APPROVED_ENCRYPTED_COLUMNS = {
    "patients.phone",
    "patients.date_of_birth",
    "intake_sessions.transcript",
    "intake_sessions.agent_state",
    "summaries.ai_draft",
    "summaries.content",
}


def all_columns():
    return [column for table in TABLES.values() for column in table.columns]


def test_only_the_approved_columns_are_encrypted():
    encrypted = {f"{c.table.name}.{c.name}" for c in all_columns() if isinstance(c.type, EncryptedValue)}
    assert encrypted == APPROVED_ENCRYPTED_COLUMNS


def test_every_table_exists():
    assert set(TABLES) == {"users", "patients", "appointments", "intake_sessions", "summaries", "audit_logs"}


def test_no_row_with_links_can_be_deleted():
    foreign_keys = [fk for table in TABLES.values() for fk in table.foreign_keys]
    assert foreign_keys
    assert all(fk.ondelete == "RESTRICT" for fk in foreign_keys)


def check_names(table_name: str) -> set[str]:
    return {c.name for c in TABLES[table_name].constraints if isinstance(c, CheckConstraint)}


def test_database_requires_consent_before_an_intake_starts():
    assert "ck_intake_sessions_consent_before_start" in check_names("intake_sessions")


def test_consent_version_is_saved_with_consent_and_language_is_checked():
    assert {
        "ck_intake_sessions_consent_version_with_consent",
        "ck_intake_sessions_language_is_supported",
    } <= check_names("intake_sessions")
    assert TABLES["intake_sessions"].c.consent_version.nullable is True


def test_withdrawn_intakes_must_hold_no_answers():
    assert "ck_intake_sessions_withdrawn_has_no_answers" in check_names("intake_sessions")


def test_database_requires_a_doctor_and_time_for_approval():
    assert "ck_summaries_approval_has_doctor_and_time" in check_names("summaries")


def test_one_intake_per_appointment_and_one_summary_per_intake():
    assert TABLES["intake_sessions"].c.appointment_id.unique
    assert TABLES["summaries"].c.intake_session_id.unique


def test_actor_roles_include_every_staff_role():
    assert {role.value for role in UserRole} <= {role.value for role in ActorRole}


def test_audit_log_rows_are_never_updated_and_hold_no_free_text():
    columns = AuditLog.__table__.columns
    assert "updated_at" not in columns
    assert str(columns["id"].type.compile(dialect=postgresql.dialect())) == "BIGINT"
    assert not any(isinstance(column.type, Text) for column in columns)


def test_audit_action_is_plain_text_so_new_actions_need_no_migration():
    action_type = AuditLog.__table__.c.action.type
    assert str(action_type.compile(dialect=postgresql.dialect())) == "VARCHAR(50)"


def test_every_audit_action_fits_its_column():
    assert all(len(action.value) <= AuditLog.__table__.c.action.type.length for action in AuditAction)


def test_appointments_have_an_end_time_and_no_overlap_rule():
    appointments = TABLES["appointments"]
    assert appointments.c.ends_at.nullable is False
    assert "ck_appointments_ends_after_start" in check_names("appointments")
    excludes = [c.name for c in appointments.constraints if isinstance(c, ExcludeConstraint)]
    assert excludes == ["ex_appointments_no_overlap"]


def test_ai_model_is_readable_and_required():
    ai_model = TABLES["summaries"].c.ai_model
    assert isinstance(ai_model.type, String) and ai_model.nullable is False


def test_intake_keeps_only_a_unique_token_hash_and_an_expiry():
    intakes = TABLES["intake_sessions"]
    assert intakes.c.token_hash.unique and intakes.c.token_hash.nullable is False
    assert intakes.c.token_expires_at.nullable is False
    assert "token" not in intakes.c  # never the raw token
    assert "ck_intake_sessions_token_hash_is_sha256_hex" in check_names("intake_sessions")


def test_appointments_can_be_read_by_time_range_alone():
    indexes = {index.name: [column.name for column in index.columns] for index in Appointment.__table__.indexes}
    assert indexes["ix_appointments_scheduled_at"] == ["scheduled_at"]
