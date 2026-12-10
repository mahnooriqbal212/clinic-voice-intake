"""Hand-written database SQL: the btree_gist extension and the triggers.

Each trigger is attached to its table's "after_create" event, so Base.metadata.create_all() builds the
same database rules as the migrations. CREATE OR REPLACE makes each function safe to run again.

Note: triggers stop the app and ordinary SQL users. A database superuser can still disable them.
"""

from sqlalchemy import DDL, Table, event

from app.db.base import Base
from app.db.models.appointment import Appointment
from app.db.models.audit_log import AuditLog
from app.db.models.summary import Summary, SummaryStatus
from app.db.models.user import UserRole

# Lets a gist index compare plain values (doctor_id =) next to time ranges, for the overlap rule
CREATE_BTREE_GIST = "CREATE EXTENSION IF NOT EXISTS btree_gist"

# Name reported with the error, so the API can turn it into "Please choose a doctor."
DOCTOR_CHECK_NAME = "appointments_doctor_is_active_doctor"

CHECK_APPOINTMENT_DOCTOR_FUNCTION = f"""
CREATE OR REPLACE FUNCTION check_appointment_doctor() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM users
        WHERE id = NEW.doctor_id
          AND role = '{UserRole.DOCTOR.value}'
          AND is_active
        FOR SHARE
    ) THEN
        RAISE EXCEPTION 'appointment doctor must be an active doctor'
            USING ERRCODE = 'check_violation', CONSTRAINT = '{DOCTOR_CHECK_NAME}';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

CHECK_APPOINTMENT_DOCTOR_TRIGGER = """
CREATE TRIGGER appointments_check_doctor
    BEFORE INSERT OR UPDATE OF doctor_id ON appointments
    FOR EACH ROW EXECUTE FUNCTION check_appointment_doctor()
"""

KEEP_AI_DRAFT_FUNCTION = """
CREATE OR REPLACE FUNCTION keep_ai_draft_unchanged() RETURNS trigger AS $$
BEGIN
    IF NEW.ai_draft IS DISTINCT FROM OLD.ai_draft OR NEW.ai_model IS DISTINCT FROM OLD.ai_model THEN
        RAISE EXCEPTION 'summaries.ai_draft and summaries.ai_model cannot be changed';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

KEEP_AI_DRAFT_TRIGGER = """
CREATE TRIGGER summaries_keep_ai_draft
    BEFORE UPDATE ON summaries
    FOR EACH ROW EXECUTE FUNCTION keep_ai_draft_unchanged()
"""

# Name reported with the error, so the API can reply "This summary is already approved..."
APPROVED_SUMMARY_LOCK_NAME = "summaries_approved_is_locked"

KEEP_APPROVED_SUMMARY_FUNCTION = f"""
CREATE OR REPLACE FUNCTION keep_approved_summary_unchanged() RETURNS trigger AS $$
BEGIN
    IF OLD.status = '{SummaryStatus.APPROVED.value}' THEN
        RAISE EXCEPTION 'an approved summary cannot be changed or removed'
            USING ERRCODE = 'check_violation', CONSTRAINT = '{APPROVED_SUMMARY_LOCK_NAME}';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

KEEP_APPROVED_SUMMARY_TRIGGER = """
CREATE TRIGGER summaries_lock_approved
    BEFORE UPDATE OR DELETE ON summaries
    FOR EACH ROW EXECUTE FUNCTION keep_approved_summary_unchanged()
"""

REFUSE_AUDIT_CHANGE_FUNCTION = """
CREATE OR REPLACE FUNCTION refuse_audit_log_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only: % is not allowed', TG_OP;
END;
$$ LANGUAGE plpgsql
"""

REFUSE_AUDIT_UPDATE_DELETE_TRIGGER = """
CREATE TRIGGER audit_logs_append_only
    BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW EXECUTE FUNCTION refuse_audit_log_change()
"""

REFUSE_AUDIT_TRUNCATE_TRIGGER = """
CREATE TRIGGER audit_logs_no_truncate
    BEFORE TRUNCATE ON audit_logs
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_audit_log_change()
"""

TRIGGERS_BY_TABLE: dict[Table, list[str]] = {
    Appointment.__table__: [CHECK_APPOINTMENT_DOCTOR_FUNCTION, CHECK_APPOINTMENT_DOCTOR_TRIGGER],
    Summary.__table__: [
        KEEP_AI_DRAFT_FUNCTION,
        KEEP_AI_DRAFT_TRIGGER,
        KEEP_APPROVED_SUMMARY_FUNCTION,
        KEEP_APPROVED_SUMMARY_TRIGGER,
    ],
    AuditLog.__table__: [
        REFUSE_AUDIT_CHANGE_FUNCTION,
        REFUSE_AUDIT_UPDATE_DELETE_TRIGGER,
        REFUSE_AUDIT_TRUNCATE_TRIGGER,
    ],
}


def as_ddl(statement: str) -> DDL:
    """Wrap plain SQL for SQLAlchemy. DDL() reads % as a placeholder, so a real % is written as %%."""
    return DDL(statement.replace("%", "%%"))


def register_database_rules() -> None:
    """Run the extension before any table is created, and each table's triggers right after it."""
    event.listen(Base.metadata, "before_create", as_ddl(CREATE_BTREE_GIST))
    for table, statements in TRIGGERS_BY_TABLE.items():
        for statement in statements:
            event.listen(table, "after_create", as_ddl(statement))


register_database_rules()
