"""Tests for making and replacing patient intake links (real Postgres)."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app.db.models import AppointmentStatus, AuditAction, IntakeSession, IntakeStatus, UserRole
from app.errors import ConflictError
from app.security.patient_tokens import hash_token
from app.services.intake_links import (
    CLOSED_INTAKE_MESSAGES,
    INTAKE_TARGET,
    NOT_SCHEDULED_MESSAGE,
    PATIENT_PAGE_PATH,
    TOKEN_QUERY_PARAMETER,
    intake_link_url,
    issue_intake_link,
)
from tests.conftest import FAKE_ENV
from tests.db_rows import add_intake, add_user, add_visit, audit_entries

pytestmark = pytest.mark.anyio


def token_in(link: str) -> str:
    return parse_qs(urlsplit(link).query)[TOKEN_QUERY_PARAMETER][0]


@pytest.fixture
async def receptionist(db):
    return await add_user(db, role=UserRole.RECEPTIONIST)


async def intake_of(db, appointment) -> IntakeSession:
    return await db.scalar(select(IntakeSession).where(IntakeSession.appointment_id == appointment.id))


def test_link_is_built_from_the_frontend_address():
    link = intake_link_url("abc_-123")
    assert link == f"{FAKE_ENV['FRONTEND_ORIGIN']}{PATIENT_PAGE_PATH}?{TOKEN_QUERY_PARAMETER}=abc_-123"


async def test_first_link_creates_a_pending_intake_storing_only_the_hash(db, receptionist):
    _, _, appointment = await add_visit(db)
    before = datetime.now(UTC)

    reply = await issue_intake_link(db, receptionist, appointment)

    intake = await intake_of(db, appointment)
    token = token_in(reply.link)
    assert intake.token_hash == hash_token(token)
    assert token not in intake.token_hash
    assert reply.intake_status is IntakeStatus.PENDING
    assert before + timedelta(hours=24) <= reply.expires_at <= datetime.now(UTC) + timedelta(hours=24)
    assert intake.token_expires_at == reply.expires_at


async def test_first_link_is_audited_as_created(db, receptionist):
    _, _, appointment = await add_visit(db)
    await issue_intake_link(db, receptionist, appointment)

    [entry] = await audit_entries(db)
    intake = await intake_of(db, appointment)
    assert (entry.action, entry.user_id, entry.target_type, entry.target_id) == (
        AuditAction.INTAKE_LINK_CREATED, receptionist.id, INTAKE_TARGET, intake.id
    )


async def test_new_link_replaces_the_hash_and_keeps_consent(db, receptionist):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment, expires_in=timedelta(hours=-1))
    intake.consent_given_at, intake.consent_version, intake.status = datetime.now(UTC), "v1", IntakeStatus.IN_PROGRESS
    old_hash = intake.token_hash
    await db.flush()

    reply = await issue_intake_link(db, receptionist, appointment)

    assert intake.token_hash != old_hash
    assert intake.token_hash == hash_token(token_in(reply.link))
    assert intake.consent_given_at is not None
    assert reply.intake_status is IntakeStatus.IN_PROGRESS
    assert intake.effective_status is IntakeStatus.IN_PROGRESS  # the new expiry is in the future
    [entry] = await audit_entries(db)
    assert entry.action == AuditAction.INTAKE_LINK_REPLACED


@pytest.mark.parametrize(
    ("consent", "expected"), [(False, IntakeStatus.PENDING), (True, IntakeStatus.IN_PROGRESS)], ids=["no consent", "consent"]
)
async def test_stored_expired_status_opens_again(db, receptionist, consent, expected):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    if consent:
        intake.consent_given_at, intake.consent_version = datetime.now(UTC), "v1"
    intake.status = IntakeStatus.EXPIRED
    await db.flush()

    reply = await issue_intake_link(db, receptionist, appointment)

    assert reply.intake_status is expected


async def test_each_link_has_a_different_token(db, receptionist):
    _, _, appointment = await add_visit(db)
    first = await issue_intake_link(db, receptionist, appointment)
    second = await issue_intake_link(db, receptionist, appointment)
    assert token_in(first.link) != token_in(second.link)


@pytest.mark.parametrize("status", [AppointmentStatus.CANCELLED, AppointmentStatus.COMPLETED])
async def test_no_link_for_a_visit_that_is_not_scheduled(db, receptionist, status):
    _, _, appointment = await add_visit(db)
    appointment.status = status
    await db.flush()

    with pytest.raises(ConflictError) as caught:
        await issue_intake_link(db, receptionist, appointment)

    assert caught.value.message == NOT_SCHEDULED_MESSAGE
    assert await audit_entries(db) == []


@pytest.mark.parametrize("status", list(CLOSED_INTAKE_MESSAGES))
async def test_no_new_link_for_a_closed_intake(db, receptionist, status):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    now = datetime.now(UTC)
    intake.consent_given_at, intake.consent_version, intake.completed_at = now, "v1", now
    intake.status = status
    old_hash = intake.token_hash
    await db.flush()

    with pytest.raises(ConflictError) as caught:
        await issue_intake_link(db, receptionist, appointment)

    assert caught.value.message == CLOSED_INTAKE_MESSAGES[status]
    assert intake.token_hash == old_hash
