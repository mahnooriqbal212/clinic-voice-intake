"""The doctor's summary review on the real app (real Postgres and Redis): read, edit, approve, compare, and the
patient's conversation. Only the doctor's own visits are reachable; every open and change is audited."""

import uuid
from datetime import timedelta

import httpx2
import pytest

from app.db.models import AuditAction, Summary, User, UserRole
from app.services.appointments import APPOINTMENT_NOT_FOUND_MESSAGE
from app.services.summaries import CHANGED_ELSEWHERE_MESSAGE, SUMMARY_APPROVED_MESSAGE
from tests.auth_helpers import token_for
from tests.db_rows import (
    VISIT_START,
    add_appointment,
    add_finished_intake,
    add_intake,
    add_patient,
    add_summary,
    add_user,
    audit_entries,
)
from tests.summary_helpers import FINISHED_TRANSCRIPT, summary_draft

pytestmark = pytest.mark.anyio

EMERGENCY_TIME = VISIT_START - timedelta(minutes=29)
DAY = {"start": VISIT_START.replace(hour=0).isoformat(), "end": VISIT_START.replace(hour=23).isoformat()}


@pytest.fixture
def client(app_client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    return app_client


@pytest.fixture
async def doctor(db) -> User:
    return await add_user(db, role=UserRole.DOCTOR)


@pytest.fixture
async def visit(db, doctor):
    """One of the doctor's appointments with a finished intake and its AI summary."""
    patient = await add_patient(db, doctor)
    appointment = await add_appointment(db, patient, doctor)
    intake = await add_finished_intake(db, appointment, FINISHED_TRANSCRIPT, emergency_at=EMERGENCY_TIME)
    summary = await add_summary(db, intake, draft=summary_draft())
    return appointment, summary


def summary_url(appointment_id: uuid.UUID, tail: str = "summary") -> str:
    return f"/doctor/appointments/{appointment_id}/{tail}"


def edit_body(current: dict, **answer_changes) -> dict:
    """An edit built from a summary reply, as an edit form would send it."""
    return {
        "revision": current["revision"],
        "overview": current.get("overview"),
        "answers": {**current["answers"], **answer_changes},
    }


async def open_summary(client, doctor, appointment) -> dict:
    response = await client.get(summary_url(appointment.id), headers=token_for(doctor))
    assert response.status_code == 200
    return response.json()


# --- reading ---


async def test_doctor_opens_their_summary_and_it_is_audited(client, db, doctor, visit):
    appointment, summary = visit

    body = await open_summary(client, doctor, appointment)

    assert (body["status"], body["revision"], body["ai_model"]) == ("draft", 1, "test-model")
    assert body["answers"]["chief_complaint"] == "Headache"
    assert "complaint_topic" not in body["answers"]
    assert body["flags"]["emergency_detected"] is True
    assert body["approved_by_name"] is None
    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id, entry.target_type, entry.target_id) == (
        AuditAction.RECORD_VIEWED,
        doctor.id,
        "summary",
        summary.id,
    )


@pytest.mark.parametrize("intake_exists", [False, True])
async def test_a_visit_without_a_summary_says_not_ready(client, db, doctor, intake_exists):
    appointment = await add_appointment(db, await add_patient(db, doctor), doctor)
    if intake_exists:
        await add_intake(db, appointment)

    response = await client.get(summary_url(appointment.id), headers=token_for(doctor))

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "summary_not_ready"
    assert await audit_entries(db) == []


async def test_conversation_shows_spoken_marks_and_check_results(client, db, doctor, visit):
    appointment, _ = visit

    response = await client.get(summary_url(appointment.id, "conversation"), headers=token_for(doctor))

    assert response.status_code == 200
    body = response.json()
    assert (body["intake_status"], body["language"]) == ("completed", "en")
    greeting, spoken, _, typed = body["messages"]
    assert (greeting["check"], greeting["source"]) == (None, None)
    assert (spoken["check"], spoken["source"]) == ("emergency", "voice")
    assert (typed["check"], typed["source"]) == ("safe", "typed")  # saved before sources existed
    [entry] = await audit_entries(db)
    assert (entry.action, entry.target_type) == (AuditAction.RECORD_VIEWED, "intake_session")


async def test_a_visit_without_a_conversation_says_so(client, db, doctor):
    appointment = await add_appointment(db, await add_patient(db, doctor), doctor)
    await add_intake(db, appointment)  # link made, nothing said yet

    response = await client.get(summary_url(appointment.id, "conversation"), headers=token_for(doctor))

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "conversation_not_found"


# --- another doctor's visit looks like no visit at all ---

ROUTES = [
    ("GET", "summary", None),
    ("PUT", "summary", {"revision": 1, "answers": {}}),
    ("POST", "summary/approve", {"revision": 1}),
    ("GET", "summary/changes", None),
    ("GET", "conversation", None),
]


@pytest.mark.parametrize(("method", "tail", "body"), ROUTES)
async def test_another_doctors_visit_looks_like_it_does_not_exist(client, db, visit, method, tail, body):
    appointment, summary = visit
    other_doctor = await add_user(db, role=UserRole.DOCTOR)
    headers = token_for(other_doctor)

    theirs = await client.request(method, summary_url(appointment.id, tail), headers=headers, json=body)
    unknown = await client.request(method, summary_url(uuid.uuid4(), tail), headers=headers, json=body)

    assert theirs.status_code == unknown.status_code == 404
    assert theirs.json() == unknown.json()
    assert theirs.json()["error"]["message"] == APPOINTMENT_NOT_FOUND_MESSAGE
    assert await audit_entries(db) == []
    await db.refresh(summary)
    assert (summary.status, summary.revision) == ("draft", 1)


# --- editing ---


async def test_doctor_edit_is_saved_while_the_ai_draft_stays_the_same(client, db, doctor, visit):
    appointment, summary = visit
    current = await open_summary(client, doctor, appointment)
    medicines = current["answers"]["medicines"]
    medicines[1] = {**medicines[1], "match": "confirmed"}
    body = edit_body(current, location="Forehead", medicines=medicines)
    body["overview"] = "Headache for two days. Chest tightness mentioned: ask at the visit."

    response = await client.put(summary_url(appointment.id), headers=token_for(doctor), json=body)

    assert response.status_code == 200
    saved = response.json()
    assert saved["revision"] == 2
    assert saved["overview"].startswith("Headache for two days.")
    assert saved["answers"]["medicines"][1]["match"] == "confirmed"
    assert "location" not in saved["unanswered"]  # filled by the doctor, so no longer unanswered
    assert saved["flags"] == current["flags"] and saved["end_reason"] == current["end_reason"]
    await db.refresh(summary)
    assert summary.ai_draft == summary_draft()
    assert summary.content["answers"]["location"] == "Forehead"
    actions = [entry.action for entry in await audit_entries(db)]
    assert actions == [AuditAction.RECORD_VIEWED, AuditAction.RECORD_EDITED]


async def test_the_doctors_unknown_survives_a_save_and_a_reload(client, doctor, visit):
    appointment, _ = visit
    current = await open_summary(client, doctor, appointment)
    await client.put(
        summary_url(appointment.id), headers=token_for(doctor), json=edit_body(current, family_history="unknown")
    )
    assert (await open_summary(client, doctor, appointment))["answers"]["family_history"] == "unknown"


async def test_a_save_that_changes_nothing_is_not_stored_or_audited(client, db, doctor, visit):
    appointment, _ = visit
    current = await open_summary(client, doctor, appointment)

    response = await client.put(summary_url(appointment.id), headers=token_for(doctor), json=edit_body(current))

    assert response.status_code == 200
    assert response.json()["revision"] == 1
    assert [entry.action for entry in await audit_entries(db)] == [AuditAction.RECORD_VIEWED]


async def test_a_save_from_an_older_copy_is_refused(client, db, doctor, visit):
    appointment, summary = visit
    first_window = await open_summary(client, doctor, appointment)
    second_window = dict(first_window)
    await client.put(summary_url(appointment.id), headers=token_for(doctor), json=edit_body(first_window, onset="Monday"))

    response = await client.put(
        summary_url(appointment.id), headers=token_for(doctor), json=edit_body(second_window, onset="Tuesday")
    )

    assert response.status_code == 409
    assert response.json()["error"]["message"] == CHANGED_ELSEWHERE_MESSAGE
    await db.refresh(summary)
    assert summary.content["answers"]["onset"] == "Monday"


async def test_an_edit_cannot_change_facts_written_by_code(client, doctor, visit):
    appointment, _ = visit
    current = await open_summary(client, doctor, appointment)
    body = {**edit_body(current), "flags": {"emergency_detected": False}}
    response = await client.put(summary_url(appointment.id), headers=token_for(doctor), json=body)
    assert response.status_code == 422


# --- approving ---


async def test_approval_locks_the_summary(client, db, doctor, visit):
    appointment, summary = visit
    current = await open_summary(client, doctor, appointment)

    approved = await client.post(
        summary_url(appointment.id, "summary/approve"), headers=token_for(doctor), json={"revision": 1}
    )

    assert approved.status_code == 200
    body = approved.json()
    assert (body["status"], body["approved_by_name"]) == ("approved", doctor.full_name)
    assert body["approved_at"] is not None
    edit = await client.put(summary_url(appointment.id), headers=token_for(doctor), json=edit_body(current))
    again = await client.post(
        summary_url(appointment.id, "summary/approve"), headers=token_for(doctor), json={"revision": body["revision"]}
    )
    for refused in (edit, again):
        assert refused.status_code == 409
        assert refused.json()["error"]["message"] == SUMMARY_APPROVED_MESSAGE
    actions = [entry.action for entry in await audit_entries(db)]
    assert actions == [AuditAction.RECORD_VIEWED, AuditAction.SUMMARY_APPROVED]
    stored = await db.get(Summary, summary.id)
    assert (stored.status, stored.approved_by_id) == ("approved", doctor.id)


async def test_approving_an_older_revision_is_refused(client, doctor, visit):
    appointment, _ = visit
    current = await open_summary(client, doctor, appointment)
    await client.put(summary_url(appointment.id), headers=token_for(doctor), json=edit_body(current, onset="Monday"))

    response = await client.post(
        summary_url(appointment.id, "summary/approve"), headers=token_for(doctor), json={"revision": 1}
    )

    assert response.status_code == 409
    assert response.json()["error"]["message"] == CHANGED_ELSEWHERE_MESSAGE


# --- comparing with the AI's original ---


async def test_changes_list_what_the_doctor_changed(client, db, doctor, visit):
    appointment, _ = visit
    current = await open_summary(client, doctor, appointment)
    body = edit_body(current, onset="Monday morning")
    body["overview"] = "Rewritten by the doctor."
    await client.put(summary_url(appointment.id), headers=token_for(doctor), json=body)

    response = await client.get(summary_url(appointment.id, "summary/changes"), headers=token_for(doctor))

    assert response.status_code == 200
    changes = response.json()
    assert changes["changed_fields"] == ["overview", "onset"]
    assert changes["ai_draft"]["answers"]["onset"] == "2 days ago"
    assert changes["current"]["answers"]["onset"] == "Monday morning"
    assert (await audit_entries(db))[-1].action == AuditAction.RECORD_VIEWED


async def test_an_untouched_summary_has_no_changes(client, doctor, visit):
    appointment, _ = visit
    response = await client.get(summary_url(appointment.id, "summary/changes"), headers=token_for(doctor))
    assert response.json()["changed_fields"] == []


# --- the "needs attention" flag ---


async def test_needs_attention_is_a_yes_no_for_reception_and_doctor(client, db, doctor, visit):
    appointment, _ = visit
    quiet = await add_appointment(db, await add_patient(db, doctor), doctor, start=VISIT_START + timedelta(hours=1))
    await add_intake(db, quiet)
    receptionist = await add_user(db, role=UserRole.RECEPTIONIST)

    for path, user in (("/reception/appointments", receptionist), ("/doctor/appointments", doctor)):
        response = await client.get(path, headers=token_for(user), params=DAY)
        flags = {item["id"]: item["needs_attention"] for item in response.json()}
        assert flags == {str(appointment.id): True, str(quiet.id): False}
        assert EMERGENCY_TIME.isoformat()[:16] not in response.text
