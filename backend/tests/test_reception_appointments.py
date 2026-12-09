"""Tests for reception's appointment endpoints on the real app (real Postgres and Redis)."""

import uuid
from datetime import timedelta

import httpx2
import pytest

from app.db.models import AppointmentStatus, AuditAction, User, UserRole
from app.schemas.appointments import RANGE_ORDER_MESSAGE, RANGE_TOO_LONG_MESSAGE
from app.services import appointments as appointment_service
from app.services.appointments import (
    APPOINTMENT_NOT_FOUND_MESSAGE,
    CHOOSE_A_DOCTOR,
    CHOOSE_A_PATIENT,
    TOO_MANY_APPOINTMENTS_MESSAGE,
)
from tests.auth_helpers import token_for
from tests.db_rows import VISIT_START, add_appointment, add_intake, add_patient, add_user, audit_entries

pytestmark = pytest.mark.anyio

DAY = {"start": VISIT_START.replace(hour=0).isoformat(), "end": (VISIT_START.replace(hour=0) + timedelta(days=1)).isoformat()}


@pytest.fixture
def client(app_client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    return app_client


@pytest.fixture
async def receptionist(db) -> User:
    return await add_user(db, role=UserRole.RECEPTIONIST)


@pytest.fixture
def headers(receptionist) -> dict[str, str]:
    return token_for(receptionist)


@pytest.fixture
async def doctor(db) -> User:
    return await add_user(db, role=UserRole.DOCTOR)


@pytest.fixture
async def patient(db, receptionist):
    return await add_patient(db, receptionist)


def booking(patient, doctor, **changes) -> dict:
    return {"patient_id": str(patient.id), "doctor_id": str(doctor.id), "scheduled_at": VISIT_START.isoformat(), **changes}


async def list_day(client, headers, **params) -> httpx2.Response:
    return await client.get("/reception/appointments", headers=headers, params={**DAY, **params})


def error_message(response: httpx2.Response) -> str:
    return response.json()["error"]["message"]


# --- book ---


async def test_receptionist_books_a_visit_with_the_default_length(client, db, headers, receptionist, patient, doctor):
    response = await client.post("/reception/appointments", headers=headers, json=booking(patient, doctor))

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "scheduled"
    assert body["patient_name"] == "Ayesha Khan"
    assert body["doctor_id"] == str(doctor.id)
    assert body["intake_status"] is None
    assert body["ends_at"] == (VISIT_START + timedelta(minutes=15)).isoformat().replace("+00:00", "Z")

    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id, entry.target_type) == (AuditAction.RECORD_CREATED, receptionist.id, "appointment")
    assert str(entry.target_id) == body["id"]


async def test_a_length_can_be_given(client, headers, patient, doctor):
    response = await client.post(
        "/reception/appointments", headers=headers, json=booking(patient, doctor, duration_minutes=40)
    )
    assert response.json()["ends_at"] == (VISIT_START + timedelta(minutes=40)).isoformat().replace("+00:00", "Z")


async def test_unknown_patient_is_refused(client, headers, doctor, patient):
    body = booking(patient, doctor, patient_id=str(uuid.uuid4()))
    response = await client.post("/reception/appointments", headers=headers, json=body)
    assert (response.status_code, error_message(response)) == (400, CHOOSE_A_PATIENT)


@pytest.mark.parametrize(
    "make_doctor",
    [
        lambda db: add_user(db, role=UserRole.DOCTOR, is_active=False),
        lambda db: add_user(db, role=UserRole.RECEPTIONIST),
    ],
    ids=["disabled doctor", "not a doctor"],
)
async def test_only_an_active_doctor_can_be_booked(client, db, headers, patient, make_doctor):
    not_bookable = await make_doctor(db)
    response = await client.post("/reception/appointments", headers=headers, json=booking(patient, not_bookable))
    assert (response.status_code, error_message(response)) == (400, CHOOSE_A_DOCTOR)


async def test_overlapping_visit_for_the_same_doctor_is_a_conflict(client, db, headers, patient, doctor):
    await add_appointment(db, patient, doctor)
    later = (VISIT_START + timedelta(minutes=10)).isoformat()

    response = await client.post("/reception/appointments", headers=headers, json=booking(patient, doctor, scheduled_at=later))

    assert response.status_code == 409
    assert error_message(response) == "That time is already booked for this doctor."


@pytest.mark.parametrize(
    "changes", [{"scheduled_at": "2026-12-08T10:00:00"}, {"duration_minutes": 241}, {"duration_minutes": 0}]
)
async def test_bad_booking_details_are_refused(client, headers, patient, doctor, changes):
    response = await client.post("/reception/appointments", headers=headers, json=booking(patient, doctor, **changes))
    assert response.status_code == 422


# --- list ---


async def test_list_shows_the_range_in_time_order_with_intake_status(client, db, headers, patient, doctor):
    second = await add_appointment(db, patient, doctor, start=VISIT_START + timedelta(hours=1))
    first = await add_appointment(db, patient, doctor)
    await add_intake(db, first)
    await add_appointment(db, patient, doctor, start=VISIT_START + timedelta(days=1))  # next day: outside

    response = await list_day(client, headers)

    assert response.status_code == 200
    items = response.json()
    assert [item["id"] for item in items] == [str(first.id), str(second.id)]
    assert [item["intake_status"] for item in items] == ["pending", None]
    assert items[0]["doctor_name"] == doctor.full_name


async def test_list_shows_an_ended_link_as_expired(client, db, headers, patient, doctor):
    appointment = await add_appointment(db, patient, doctor)
    await add_intake(db, appointment, expires_in=timedelta(minutes=-1))

    [item] = (await list_day(client, headers)).json()

    assert item["intake_status"] == "expired"


async def test_range_includes_its_start_and_excludes_its_end(client, db, headers, patient, doctor):
    at_start = await add_appointment(db, patient, doctor)
    await add_appointment(db, patient, doctor, start=VISIT_START + timedelta(hours=1))
    params = {"start": VISIT_START.isoformat(), "end": (VISIT_START + timedelta(hours=1)).isoformat()}

    items = (await client.get("/reception/appointments", headers=headers, params=params)).json()

    assert [item["id"] for item in items] == [str(at_start.id)]


async def test_list_can_show_one_doctor_only(client, db, headers, patient, doctor):
    other_doctor = await add_user(db, role=UserRole.DOCTOR)
    mine = await add_appointment(db, patient, doctor)
    await add_appointment(db, patient, other_doctor)

    items = (await list_day(client, headers, doctor_id=str(doctor.id))).json()

    assert [item["id"] for item in items] == [str(mine.id)]


@pytest.mark.parametrize(
    ("params", "problem"),
    [
        ({"start": DAY["end"], "end": DAY["start"]}, RANGE_ORDER_MESSAGE),
        ({"end": (VISIT_START + timedelta(days=32)).isoformat()}, RANGE_TOO_LONG_MESSAGE),
        ({"start": "2026-12-08T00:00:00"}, "timezone"),
        ({"page": 2}, "Extra inputs"),
    ],
    ids=["backwards", "too long", "no time zone", "unknown parameter"],
)
async def test_bad_ranges_are_refused(client, headers, params, problem):
    response = await list_day(client, headers, **params)
    assert response.status_code == 422
    assert problem in str(response.json()["error"]["fields"])


async def test_a_range_with_too_many_appointments_asks_for_a_shorter_one(client, db, headers, patient, doctor, monkeypatch):
    monkeypatch.setattr(appointment_service, "MAX_APPOINTMENT_ROWS", 2)
    for hour in range(3):
        await add_appointment(db, patient, doctor, start=VISIT_START + timedelta(hours=hour))

    response = await list_day(client, headers)

    assert (response.status_code, error_message(response)) == (400, TOO_MANY_APPOINTMENTS_MESSAGE)


# --- cancel and complete ---


@pytest.mark.parametrize(("action", "status"), [("cancel", "cancelled"), ("complete", "completed")])
async def test_scheduled_visit_can_be_cancelled_or_completed(client, db, headers, receptionist, patient, doctor, action, status):
    appointment = await add_appointment(db, patient, doctor)

    response = await client.post(f"/reception/appointments/{appointment.id}/{action}", headers=headers)

    assert response.status_code == 200
    assert response.json()["status"] == status
    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id, entry.target_id) == (AuditAction.RECORD_EDITED, receptionist.id, appointment.id)


@pytest.mark.parametrize("current", [AppointmentStatus.CANCELLED, AppointmentStatus.COMPLETED])
@pytest.mark.parametrize("action", ["cancel", "complete"])
async def test_finished_or_cancelled_visit_cannot_change(client, db, headers, patient, doctor, current, action):
    appointment = await add_appointment(db, patient, doctor, status=current)

    response = await client.post(f"/reception/appointments/{appointment.id}/{action}", headers=headers)

    assert response.status_code == 409
    assert error_message(response) == f"This appointment is already {current.value} and cannot be changed."
    assert await audit_entries(db) == []


async def test_a_cancelled_time_can_be_booked_again(client, db, headers, patient, doctor):
    appointment = await add_appointment(db, patient, doctor)
    await client.post(f"/reception/appointments/{appointment.id}/cancel", headers=headers)

    response = await client.post("/reception/appointments", headers=headers, json=booking(patient, doctor))

    assert response.status_code == 201


@pytest.mark.parametrize("action", ["cancel", "complete"])
async def test_unknown_appointment_is_not_found(client, headers, action):
    response = await client.post(f"/reception/appointments/{uuid.uuid4()}/{action}", headers=headers)
    assert (response.status_code, error_message(response)) == (404, APPOINTMENT_NOT_FOUND_MESSAGE)
