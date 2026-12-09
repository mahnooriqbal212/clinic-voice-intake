"""All database tables. Importing this package registers every table and trigger on Base.metadata."""

from app.db.models.appointment import Appointment, AppointmentStatus
from app.db.models.audit_log import ActorRole, AuditAction, AuditLog
from app.db.models.intake_session import IntakeLanguage, IntakeSession, IntakeStatus
from app.db.models.patient import Patient
from app.db.models.summary import Summary, SummaryStatus
from app.db.models.user import User, UserRole

# Imported last, after every table exists: attaches the extension and triggers to table creation
import app.db.ddl  # noqa: E402, F401

__all__ = [
    "ActorRole",
    "Appointment",
    "AppointmentStatus",
    "AuditAction",
    "AuditLog",
    "IntakeLanguage",
    "IntakeSession",
    "IntakeStatus",
    "Patient",
    "Summary",
    "SummaryStatus",
    "User",
    "UserRole",
]
