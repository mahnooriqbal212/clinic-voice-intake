"""Tests for the doctor's own-appointment endpoints on the real app (real Postgres and Redis)."""

import uuid
from datetime import timedelta

import httpx2
import pytest

from app.db.models import AuditAction, User, UserRole
from app.services.appointments import APPOINTMENT_NOT_FOUND_MESSAGE
from tests.auth_helpers import token_for
from tests.db_rows import VISIT_START, add_appointment, add_intake, add_patient, add_user, audit_entries

pytestmark = pytest.mark.anyio

DAY = {"start": VISIT_START.replace(hour=0).isoformat(), "end": (VISIT_START.replace(hour=0) + timedelta(days=1)).isoformat()}


@pytest.fixture
def client(app_client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    return app_client


@pytest.fixture
async def doctor(db) -> User:
    return await add_user(db, role=UserRole.DOCTOR)


@pytest.fixture
async def other_doctor(db) -> User:
    return await add_user(db, role=UserRole.DOCTOR)


@pytest.fixture
async def patient(db, doctor):
    return await add_patient(db, doctor)


async def test_doctor_sees_only_their_own_appointments(client, db, doctor, other_doctor, patient):
    later = await add_appointment(db, patient, doctor, start=VISIT_START + timedelta(hours=2))
    mine = await add_appointment(db, patient, doctor)
    await add_intake(db, mine)
    await add_appointment(db, patient, other_doctor)

    response = await client.get("/doctor/appointments", headers=token_for(doctor), params=DAY)

    assert response.status_code == 200
    items = response.json()
    assert [item["id"] for item in items] == [str(mine.id), str(later.id)]
    first = items[0]
    assert (first["patient_name"], first["patient_date_of_birth"]) == ("Ayesha Khan", "1990-05-14")
    assert first["intake_status"] == "pending"


async def test_doctor_view_has_no_phone_and_no_doctor_fields(client, db, doctor, patient):
    await add_appointment(db, patient, doctor)
    [item] = (await client.get("/doctor/appointments", headers=token_for(doctor), params=DAY)).json()
    assert not {"phone", "doctor_id", "doctor_name"} & item.keys()


async def test_listing_is_not_audited(client, db, doctor, patient):
    await add_appointment(db, patient, doctor)
    await client.get("/doctor/appointments", headers=token_for(doctor), params=DAY)
    assert await audit_entries(db) == []


async def test_list_needs_a_valid_range(client, doctor):
    response = await client.get("/doctor/appointments", headers=token_for(doctor), params={"start": DAY["start"]})
    assert response.status_code == 422


async def test_doctor_cannot_ask_for_another_doctors_list(client, db, doctor, other_doctor, patient):
    await add_appointment(db, patient, other_doctor)
    params = {**DAY, "doctor_id": str(other_doctor.id)}
    assert (await client.get("/doctor/appointments", headers=token_for(doctor), params=params)).status_code == 422


async def test_opening_my_appointment_is_audited(client, db, doctor, patient):
    appointment = await add_appointment(db, patient, doctor)

    response = await client.get(f"/doctor/appointments/{appointment.id}", headers=token_for(doctor))

    assert response.status_code == 200
    assert response.json()["id"] == str(appointment.id)
    assert response.json()["intake_status"] is None
    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id, entry.target_type, entry.target_id) == (
        AuditAction.RECORD_VIEWED,
        doctor.id,
        "appointment",
        appointment.id,
    )


async def test_another_doctors_appointment_looks_like_it_does_not_exist(client, db, doctor, other_doctor, patient):
    theirs = await add_appointment(db, patient, other_doctor)

    response_for_theirs = await client.get(f"/doctor/appointments/{theirs.id}", headers=token_for(doctor))
    response_for_unknown = await client.get(f"/doctor/appointments/{uuid.uuid4()}", headers=token_for(doctor))

    assert response_for_theirs.status_code == response_for_unknown.status_code == 404
    assert response_for_theirs.json() == response_for_unknown.json()
    assert response_for_theirs.json()["error"]["message"] == APPOINTMENT_NOT_FOUND_MESSAGE
    assert await audit_entries(db) == []
