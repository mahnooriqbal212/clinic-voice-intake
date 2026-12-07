"""All database tables. Importing this package registers every table on Base.metadata."""

from app.db.models.appointment import Appointment, AppointmentStatus
from app.db.models.audit_log import ActorRole, AuditAction, AuditLog
from app.db.models.intake_session import IntakeSession, IntakeStatus
from app.db.models.patient import Patient
from app.db.models.summary import Summary, SummaryStatus
from app.db.models.user import User, UserRole

__all__ = [
    "ActorRole",
    "Appointment",
    "AppointmentStatus",
    "AuditAction",
    "AuditLog",
    "IntakeSession",
    "IntakeStatus",
    "Patient",
    "Summary",
    "SummaryStatus",
    "User",
    "UserRole",
]
