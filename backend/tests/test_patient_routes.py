"""Tests for the patient endpoints on the real app (real Postgres and Redis): link check, limits, consent, withdrawal."""

import secrets
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from redis.asyncio import Redis

from app.config import get_settings
from app.db.models import ActorRole, Appointment, AppointmentStatus, AuditAction, IntakeLanguage, IntakeStatus, UserRole
from app.db.redis import get_redis
from app.errors import IntakeLinkError
from app.main import app
from app.security.patient_tokens import hash_token
from app.services.consent import CONSENT_TEXTS, CONSENT_VERSION
from app.services.intake_links import INTAKE_TARGET
from app.services.patient_intake import CONSENT_CHANGED_MESSAGE
from tests.auth_helpers import intake_header, token_for
from tests.db_rows import VISIT_START, add_patient_link, add_user, audit_entries

pytestmark = pytest.mark.anyio

SESSION = "/patient/session"
CONSENT = "/patient/consent"
WITHDRAW = "/patient/withdraw"
ACCEPT = {"consent_version": CONSENT_VERSION, "language": "ur-roman"}
SESSION_FIELDS = {
    "status",
    "consent_needed",
    "language",
    "link_expires_at",
    "visit_starts_at",
    "doctor_name",
    "consent_version",
    "consent_texts",
}


@pytest.fixture
def client(app_client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    return app_client


def use_limits(monkeypatch, **values: str) -> None:
    for name, value in values.items():
        monkeypatch.setenv(name.upper(), value)
    get_settings.cache_clear()


async def appointment_of(db, intake) -> Appointment:
    return await db.get(Appointment, intake.appointment_id)


async def give_consent_directly(db, intake) -> None:
    intake.consent_given_at, intake.consent_version, intake.status = datetime.now(UTC), CONSENT_VERSION, IntakeStatus.IN_PROGRESS
    await db.flush()


# --- the session reply ---


async def test_working_link_shows_the_patients_own_session(client, db):
    intake, token = await add_patient_link(db)

    response = await client.get(SESSION, headers=intake_header(token))

    assert response.status_code == 200
    body = response.json()
    assert set(body) == SESSION_FIELDS
    assert body["status"] == "pending"
    assert body["consent_needed"] is True
    assert body["language"] is None
    assert body["doctor_name"] == "Synthetic Staff"
    assert body["visit_starts_at"] == VISIT_START.isoformat().replace("+00:00", "Z")
    assert body["consent_version"] == CONSENT_VERSION
    assert body["consent_texts"] == {language.value: text for language, text in CONSENT_TEXTS.items()}


async def test_session_never_shows_identity_ids_or_secrets(client, db):
    intake, token = await add_patient_link(db)
    appointment = await appointment_of(db, intake)

    text = (await client.get(SESSION, headers=intake_header(token))).text

    for secret in ("Ayesha Khan", "0300-1234567", "1990-05-14", token, intake.token_hash):
        assert secret not in text
    for record_id in (intake.id, appointment.id, appointment.patient_id, appointment.doctor_id):
        assert str(record_id) not in text


async def test_each_link_opens_only_its_own_session(client, db):
    _, first_token = await add_patient_link(db)
    _, second_token = await add_patient_link(db, start=VISIT_START + timedelta(days=2))

    first = (await client.get(SESSION, headers=intake_header(first_token))).json()
    second = (await client.get(SESSION, headers=intake_header(second_token))).json()

    assert first["visit_starts_at"] != second["visit_starts_at"]
    assert second["visit_starts_at"].startswith((VISIT_START + timedelta(days=2)).date().isoformat())


# --- every bad link gets the same reply ---


async def bad_link_headers(db, kind: str) -> dict[str, str]:
    """Headers carrying one kind of bad link."""
    if kind == "missing":
        return {}
    if kind == "unknown":
        return intake_header(secrets.token_urlsafe(32))
    if kind == "oversized":
        return intake_header("a" * 500)
    intake, token = await add_patient_link(db, expires_in=timedelta(hours=-1 if kind == "expired" else 1))
    now = datetime.now(UTC)
    if kind in ("completed", "withdrawn"):
        intake.consent_given_at, intake.consent_version, intake.completed_at = now, CONSENT_VERSION, now
        intake.status = IntakeStatus(kind)
    if kind in ("cancelled visit", "completed visit"):
        (await appointment_of(db, intake)).status = AppointmentStatus(kind.split()[0])
    await db.flush()
    return intake_header(token)


BAD_LINKS = ["missing", "unknown", "oversized", "expired", "completed", "withdrawn", "cancelled visit", "completed visit"]


@pytest.mark.parametrize("kind", BAD_LINKS)
@pytest.mark.parametrize("method_and_path", [("GET", SESSION), ("POST", CONSENT), ("POST", WITHDRAW)], ids=str)
async def test_every_bad_link_gets_the_same_reply(client, db, kind, method_and_path):
    method, path = method_and_path

    response = await client.request(method, path, headers=await bad_link_headers(db, kind), json=ACCEPT)

    assert response.status_code == 401
    assert response.json() == IntakeLinkError().to_dict()
    assert "www-authenticate" not in response.headers
    assert await audit_entries(db) == []


async def test_replacing_a_link_stops_the_old_token(client, db):
    receptionist = await add_user(db, role=UserRole.RECEPTIONIST)
    intake, old_token = await add_patient_link(db)
    url = f"/reception/appointments/{intake.appointment_id}/intake-link"

    reply = await client.post(url, headers=token_for(receptionist))
    new_token = reply.json()["link"].split("t=", 1)[1]

    assert (await client.get(SESSION, headers=intake_header(old_token))).status_code == 401
    assert (await client.get(SESSION, headers=intake_header(new_token))).status_code == 200


# --- limits ---


async def test_too_many_requests_for_one_intake_get_429(client, db, monkeypatch):
    use_limits(monkeypatch, patient_max_requests="2")
    _, token = await add_patient_link(db)
    _, other_token = await add_patient_link(db, start=VISIT_START + timedelta(days=1))

    replies = [await client.get(SESSION, headers=intake_header(token)) for _ in range(3)]

    assert [reply.status_code for reply in replies] == [200, 200, 429]
    assert 1 <= int(replies[2].headers["retry-after"]) <= 15 * 60
    assert (await client.get(SESSION, headers=intake_header(other_token))).status_code == 200


async def test_too_many_bad_links_from_one_ip_get_429_but_working_links_still_work(client, db, monkeypatch):
    use_limits(monkeypatch, patient_ip_max_bad_links="2")
    _, token = await add_patient_link(db)
    bad = intake_header(secrets.token_urlsafe(32))

    replies = [await client.get(SESSION, headers=bad) for _ in range(3)]

    assert [reply.status_code for reply in replies] == [401, 401, 429]
    assert "retry-after" in replies[2].headers
    assert (await client.get(SESSION, headers=intake_header(token))).status_code == 200


async def test_redis_keys_expire_and_hold_no_token_material(client, db, redis):
    intake, token = await add_patient_link(db)
    await client.get(SESSION, headers=intake_header(token))
    await client.get(SESSION, headers=intake_header("not-a-real-link"))

    keys = sorted(await redis.keys("*"))

    assert keys == sorted([f"patient:intake-hits:{intake.id}", "patient:bad-link-ip:127.0.0.1"])
    for key in keys:
        assert 0 < await redis.ttl(key) <= 15 * 60
        assert token not in key and hash_token(token) not in key


async def test_patient_request_with_redis_down_replies_503(client, db):
    _, token = await add_patient_link(db)
    down = Redis.from_url("redis://:fake@127.0.0.1:1/0")
    app.dependency_overrides[get_redis] = lambda: down
    try:
        response = await client.get(SESSION, headers=intake_header(token))
    finally:
        await down.aclose()

    assert response.status_code == 503


# --- consent ---


async def test_accepting_consent_starts_the_intake(client, db):
    intake, token = await add_patient_link(db)

    response = await client.post(CONSENT, headers=intake_header(token), json=ACCEPT)

    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["consent_needed"], body["language"]) == ("in_progress", False, "ur-roman")
    await db.refresh(intake)
    assert intake.status is IntakeStatus.IN_PROGRESS
    assert intake.consent_version == CONSENT_VERSION
    assert intake.language == IntakeLanguage.ROMAN_URDU
    assert intake.consent_given_at is not None


async def test_consent_is_audited_as_a_patient_action(client, db):
    intake, token = await add_patient_link(db)
    await client.post(CONSENT, headers=intake_header(token), json=ACCEPT)

    [entry] = await audit_entries(db)
    assert (entry.action, entry.actor_role, entry.user_id, entry.target_type, entry.target_id) == (
        AuditAction.CONSENT_GIVEN, ActorRole.PATIENT, None, INTAKE_TARGET, intake.id
    )


async def test_accepting_twice_changes_nothing(client, db):
    intake, token = await add_patient_link(db)
    await client.post(CONSENT, headers=intake_header(token), json=ACCEPT)
    await db.refresh(intake)
    first_time = intake.consent_given_at

    again = await client.post(CONSENT, headers=intake_header(token), json={**ACCEPT, "language": "en"})

    assert again.status_code == 200
    await db.refresh(intake)
    assert (intake.consent_given_at, intake.language) == (first_time, "ur-roman")
    assert len(await audit_entries(db)) == 1


async def test_an_old_consent_version_is_refused(client, db):
    intake, token = await add_patient_link(db)

    response = await client.post(CONSENT, headers=intake_header(token), json={**ACCEPT, "consent_version": "v0"})

    assert response.status_code == 409
    assert response.json()["error"]["message"] == CONSENT_CHANGED_MESSAGE
    await db.refresh(intake)
    assert intake.consent_given_at is None
    assert await audit_entries(db) == []


@pytest.mark.parametrize(
    "body",
    [{**ACCEPT, "language": "fr"}, {"consent_version": CONSENT_VERSION}, {**ACCEPT, "status": "completed"}, {}],
    ids=["unknown language", "no language", "extra field", "empty"],
)
async def test_consent_body_is_checked(client, db, body):
    _, token = await add_patient_link(db)
    response = await client.post(CONSENT, headers=intake_header(token), json=body)
    assert response.status_code == 422


async def test_reception_sees_the_intake_in_progress_after_consent(client, db):
    receptionist = await add_user(db, role=UserRole.RECEPTIONIST)
    _, token = await add_patient_link(db)
    await client.post(CONSENT, headers=intake_header(token), json=ACCEPT)
    day = {"start": VISIT_START.replace(hour=0).isoformat(), "end": VISIT_START.replace(hour=23).isoformat()}

    [item] = (await client.get("/reception/appointments", headers=token_for(receptionist), params=day)).json()

    assert item["intake_status"] == "in_progress"


# --- withdrawal ---


async def test_withdrawal_needs_consent_first(client, db):
    _, token = await add_patient_link(db)

    response = await client.post(WITHDRAW, headers=intake_header(token))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "consent_required"


async def test_withdrawal_removes_answers_and_stops_the_link(client, db):
    intake, token = await add_patient_link(db)
    await give_consent_directly(db, intake)
    intake.transcript = [{"role": "patient", "text": "Sir mein dard hai"}]
    intake.agent_state = {"answers": {"chief_complaint": "sar dard"}}
    await db.flush()

    response = await client.post(WITHDRAW, headers=intake_header(token))

    assert response.status_code == 204
    await db.refresh(intake)
    assert (intake.status, intake.transcript, intake.agent_state) == (IntakeStatus.WITHDRAWN, None, None)
    assert intake.consent_given_at is not None
    [entry] = await audit_entries(db)
    assert (entry.action, entry.actor_role, entry.target_id) == (AuditAction.CONSENT_WITHDRAWN, ActorRole.PATIENT, intake.id)
    assert (await client.get(SESSION, headers=intake_header(token))).status_code == 401


async def test_reception_sees_withdrawn_and_cannot_make_a_new_link(client, db):
    receptionist = await add_user(db, role=UserRole.RECEPTIONIST)
    intake, token = await add_patient_link(db)
    await give_consent_directly(db, intake)
    await client.post(WITHDRAW, headers=intake_header(token))
    day = {"start": VISIT_START.replace(hour=0).isoformat(), "end": VISIT_START.replace(hour=23).isoformat()}

    [item] = (await client.get("/reception/appointments", headers=token_for(receptionist), params=day)).json()
    new_link = await client.post(f"/reception/appointments/{intake.appointment_id}/intake-link", headers=token_for(receptionist))

    assert item["intake_status"] == "withdrawn"
    assert new_link.status_code == 409
