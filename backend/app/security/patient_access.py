"""How a patient reaches their own intake: the link token, sent in the X-Intake-Token header.

The token travels in a header, never in an address, because web servers write addresses to their logs.
Every bad link (missing, unknown, expired, finished, withdrawn, or its visit no longer scheduled) gets the same
401, so a caller learns nothing about why.

Redis keys (every one expires by itself):
  patient:intake-hits:<intake id>  requests for one intake in the current window. Like a ticket allowing 300
                                   turnstile passes per quarter hour. No token material is ever put in Redis.
  patient:bad-link-ip:<ip>         bad links sent from one IP address in the current window. Only bad links
                                   count, so patients with working links are never slowed down, even though
                                   they all reach the API through the same frontend server.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Appointment, AppointmentStatus, IntakeSession, User
from app.db.models.intake_session import OPEN_STATUSES
from app.db.redis import RedisClient
from app.db.session import DbSession
from app.errors import ConsentRequiredError, IntakeLinkError
from app.security.patient_tokens import hash_token
from app.security.rate_limit import RateLimit, client_ip, enforce_limit

INTAKE_TOKEN_HEADER = "X-Intake-Token"
MAX_TOKEN_LENGTH = 128  # real tokens are 43 characters; anything far longer is refused without hashing
INTAKE_HITS_PREFIX = "patient:intake-hits"
BAD_LINK_IP_PREFIX = "patient:bad-link-ip"

# auto_error=False: a missing header gets the same reply as every other bad link
intake_token_scheme = APIKeyHeader(
    name=INTAKE_TOKEN_HEADER,
    scheme_name="IntakeToken",
    auto_error=False,
    description="Paste the t=... value from a patient's intake link.",
)


@dataclass(frozen=True, slots=True)
class PatientIntake:
    """The intake a working link opens, with the visit it belongs to and the doctor's name."""

    intake: IntakeSession
    appointment: Appointment
    doctor_name: str


def window_seconds() -> int:
    return get_settings().patient_window_minutes * 60


def intake_limit() -> RateLimit:
    return RateLimit(max_hits=get_settings().patient_max_requests, window_seconds=window_seconds())


def bad_link_limit() -> RateLimit:
    return RateLimit(max_hits=get_settings().patient_ip_max_bad_links, window_seconds=window_seconds())


def intake_hits_key(intake: IntakeSession) -> str:
    return f"{INTAKE_HITS_PREFIX}:{intake.id}"


def bad_link_key(ip: str) -> str:
    return f"{BAD_LINK_IP_PREFIX}:{ip}"


def link_is_active(found: PatientIntake) -> bool:
    """True while the link works: the intake is open, its time has not run out, and the visit is still scheduled."""
    return (
        found.intake.effective_status in OPEN_STATUSES
        and found.appointment.status is AppointmentStatus.SCHEDULED
    )


async def find_by_token(db: AsyncSession, token: str) -> PatientIntake | None:
    """Look up the intake whose stored hash matches the token (one lookup on the unique token_hash index)."""
    statement = (
        select(IntakeSession, Appointment, User.full_name)
        .join(Appointment, Appointment.id == IntakeSession.appointment_id)
        .join(User, User.id == Appointment.doctor_id)
        .where(IntakeSession.token_hash == hash_token(token))
    )
    row = (await db.execute(statement)).one_or_none()
    return PatientIntake(*row) if row else None


async def find_active_intake(db: AsyncSession, token: str | None) -> PatientIntake | None:
    """The intake a token opens, or None for a missing, oversized, unknown or no longer active link."""
    if not token or len(token) > MAX_TOKEN_LENGTH:
        return None
    found = await find_by_token(db, token)
    return found if found and link_is_active(found) else None


async def refuse_bad_link(redis: RedisClient, request: Request) -> IntakeLinkError:
    """Count a bad link for the caller's IP (429 once over the limit) and return the one bad-link error."""
    await enforce_limit(redis, bad_link_key(client_ip(request)), bad_link_limit())
    return IntakeLinkError()


async def get_patient_intake(
    request: Request,
    token: Annotated[str | None, Depends(intake_token_scheme)],
    db: DbSession,
    redis: RedisClient,
) -> PatientIntake:
    """The patient's own intake, opened by the token in X-Intake-Token. Counts toward the intake's limit.

    If Redis cannot be reached, counting raises and the request gets a 503 (fail closed).
    """
    found = await find_active_intake(db, token)
    if found is None:
        raise await refuse_bad_link(redis, request)
    await enforce_limit(redis, intake_hits_key(found.intake), intake_limit())
    return found


PatientIntakeDep = Annotated[PatientIntake, Depends(get_patient_intake)]


async def get_consented_intake(patient: PatientIntakeDep) -> PatientIntake:
    """The patient's own intake, refusing (403) until the patient has accepted the consent."""
    if patient.intake.consent_given_at is None:
        raise ConsentRequiredError()
    return patient


ConsentedIntake = Annotated[PatientIntake, Depends(get_consented_intake)]
