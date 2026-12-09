"""Tests for reception's intake link endpoint on the real app (real Postgres and Redis)."""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from sqlalchemy import select

from app.db.models import AppointmentStatus, AuditAction, IntakeSession, IntakeStatus, UserRole
from app.security.patient_tokens import hash_token
from app.services.intake_links import CLOSED_INTAKE_MESSAGES, NOT_SCHEDULED_MESSAGE, TOKEN_QUERY_PARAMETER
from tests.auth_helpers import token_for
from tests.db_rows import VISIT_START, add_intake, add_user, add_visit, audit_entries

pytestmark = pytest.mark.anyio


@pytest.fixture
def client(app_client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    return app_client


@pytest.fixture
async def receptionist(db):
    return await add_user(db, role=UserRole.RECEPTIONIST)


@pytest.fixture
def headers(receptionist) -> dict[str, str]:
    return token_for(receptionist)


def link_url(appointment_id) -> str:
    return f"/reception/appointments/{appointment_id}/intake-link"


def token_in(reply: httpx2.Response) -> str:
    return parse_qs(urlsplit(reply.json()["link"]).query)[TOKEN_QUERY_PARAMETER][0]


async def stored_hashes(db) -> set[str]:
    return set(await db.scalars(select(IntakeSession.token_hash)))


async def test_receptionist_gets_a_link_that_is_never_cached(client, db, headers, receptionist):
    _, _, appointment = await add_visit(db)

    response = await client.post(link_url(appointment.id), headers=headers)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"link", "expires_at", "intake_status"}
    assert body["intake_status"] == "pending"
    assert await stored_hashes(db) == {hash_token(token_in(response))}
    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id) == (AuditAction.INTAKE_LINK_CREATED, receptionist.id)


async def test_new_link_stops_the_old_one_at_once(client, db, headers):
    _, _, appointment = await add_visit(db)
    first = await client.post(link_url(appointment.id), headers=headers)

    second = await client.post(link_url(appointment.id), headers=headers)

    assert second.status_code == 200
    assert await stored_hashes(db) == {hash_token(token_in(second))}  # the first token matches nothing now
    assert hash_token(token_in(first)) not in await stored_hashes(db)
    assert [entry.action for entry in await audit_entries(db)] == [
        AuditAction.INTAKE_LINK_CREATED, AuditAction.INTAKE_LINK_REPLACED
    ]


async def test_appointment_list_shows_the_new_link_as_pending(client, db, headers):
    _, _, appointment = await add_visit(db)
    await client.post(link_url(appointment.id), headers=headers)
    day = {"start": VISIT_START.replace(hour=0).isoformat(), "end": VISIT_START.replace(hour=23).isoformat()}

    [item] = (await client.get("/reception/appointments", headers=headers, params=day)).json()

    assert item["intake_status"] == "pending"


async def test_expired_link_can_be_replaced(client, db, headers):
    _, _, appointment = await add_visit(db)
    await add_intake(db, appointment, expires_in=timedelta(hours=-1))

    response = await client.post(link_url(appointment.id), headers=headers)

    assert response.status_code == 200
    assert response.json()["intake_status"] == "pending"


@pytest.mark.parametrize("status", [AppointmentStatus.CANCELLED, AppointmentStatus.COMPLETED])
async def test_no_link_for_a_visit_that_is_not_scheduled(client, db, headers, status):
    _, _, appointment = await add_visit(db)
    appointment.status = status
    await db.flush()

    response = await client.post(link_url(appointment.id), headers=headers)

    assert response.status_code == 409
    assert response.json()["error"]["message"] == NOT_SCHEDULED_MESSAGE
    assert await audit_entries(db) == []


@pytest.mark.parametrize("status", list(CLOSED_INTAKE_MESSAGES))
async def test_no_new_link_for_a_closed_intake(client, db, headers, status):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    now = datetime.now(UTC)
    intake.consent_given_at, intake.consent_version, intake.completed_at = now, "v1", now
    intake.status = status
    await db.flush()

    response = await client.post(link_url(appointment.id), headers=headers)

    assert response.status_code == 409
    assert response.json()["error"]["message"] == CLOSED_INTAKE_MESSAGES[status]


async def test_unknown_appointment_gives_404(client, headers):
    response = await client.post(link_url(uuid.uuid4()), headers=headers)
    assert response.status_code == 404


async def test_the_token_never_reaches_the_logs(client, db, headers, caplog):
    _, _, appointment = await add_visit(db)
    caplog.set_level(logging.DEBUG)

    response = await client.post(link_url(appointment.id), headers=headers)

    token = token_in(response)
    assert token not in caplog.text
    assert hash_token(token) not in caplog.text


async def test_intake_status_stays_unchanged_for_reception_after_consent(client, db, headers):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    intake.consent_given_at, intake.consent_version, intake.status = datetime.now(UTC), "v1", IntakeStatus.IN_PROGRESS
    await db.flush()

    response = await client.post(link_url(appointment.id), headers=headers)

    assert response.json()["intake_status"] == "in_progress"
    assert "consent" not in response.text
