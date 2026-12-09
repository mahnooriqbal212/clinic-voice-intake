"""Tests for reception's doctor list and patient endpoints on the real app (real Postgres and Redis)."""

import uuid
from datetime import date, timedelta

import httpx2
import pytest

from app.db.models import AuditAction, Patient, User, UserRole
from app.schemas.patients import (
    EMPTY_FIELD_MESSAGE,
    INVALID_BIRTH_DATE_MESSAGE,
    INVALID_PHONE_MESSAGE,
    NOTHING_TO_CHANGE_MESSAGE,
)
from app.services.patients import PATIENT_NOT_FOUND_MESSAGE
from tests.auth_helpers import token_for
from tests.db_rows import add_patient, add_user, audit_entries

pytestmark = pytest.mark.anyio

NEW_PATIENT = {"full_name": "  Bilal Ahmed ", "phone": " +92 300-7654321 ", "date_of_birth": "1985-03-02"}


@pytest.fixture
def client(app_client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    return app_client


@pytest.fixture
async def receptionist(db) -> User:
    return await add_user(db, role=UserRole.RECEPTIONIST)


@pytest.fixture
def headers(receptionist) -> dict[str, str]:
    return token_for(receptionist)


async def named_patient(db, created_by: User, full_name: str) -> Patient:
    patient = await add_patient(db, created_by)
    patient.full_name = full_name
    await db.flush()
    return patient


def field_problem(response: httpx2.Response) -> str:
    [problem] = response.json()["error"]["fields"]
    return problem["problem"]


# --- doctors ---


async def test_doctor_list_shows_only_active_doctors_by_name(client, db, headers):
    doctor_b = await add_user(db, role=UserRole.DOCTOR)
    doctor_b.full_name = "Dr B"
    doctor_a = await add_user(db, role=UserRole.DOCTOR)
    doctor_a.full_name = "Dr A"
    await add_user(db, role=UserRole.DOCTOR, is_active=False)
    await add_user(db, role=UserRole.RECEPTIONIST)
    await db.flush()

    response = await client.get("/reception/doctors", headers=headers)

    assert response.status_code == 200
    assert response.json() == [
        {"id": str(doctor_a.id), "full_name": "Dr A"},
        {"id": str(doctor_b.id), "full_name": "Dr B"},
    ]


# --- register ---


async def test_receptionist_registers_a_patient(client, db, headers, receptionist):
    response = await client.post("/reception/patients", headers=headers, json=NEW_PATIENT)

    assert response.status_code == 201
    body = response.json()
    assert (body["full_name"], body["phone"], body["date_of_birth"]) == ("Bilal Ahmed", "+92 300-7654321", "1985-03-02")
    patient = await db.get(Patient, body["id"])
    assert patient.created_by_id == receptionist.id

    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id, entry.target_type) == (AuditAction.RECORD_CREATED, receptionist.id, "patient")
    assert str(entry.target_id) == body["id"]


@pytest.mark.parametrize("phone", ["123-45-6", "0300-12AB567", "--03001234567", "0300 1234567 ext 2", "+" + "1" * 16])
async def test_invalid_phone_is_refused(client, headers, phone):
    response = await client.post("/reception/patients", headers=headers, json={**NEW_PATIENT, "phone": phone})
    assert response.status_code == 422
    assert INVALID_PHONE_MESSAGE in field_problem(response)


@pytest.mark.parametrize("birth_date", [date.today() + timedelta(days=1), date(1899, 12, 31)])
async def test_unreal_birth_date_is_refused(client, headers, birth_date):
    body = {**NEW_PATIENT, "date_of_birth": birth_date.isoformat()}
    response = await client.post("/reception/patients", headers=headers, json=body)
    assert response.status_code == 422
    assert INVALID_BIRTH_DATE_MESSAGE in field_problem(response)


# --- list and search ---


async def test_list_is_in_name_order_and_pages(client, db, headers, receptionist):
    for name in ["Zara", "Ali", "Maryam"]:
        await named_patient(db, receptionist, name)

    first = (await client.get("/reception/patients", headers=headers, params={"limit": 2})).json()
    second = (await client.get("/reception/patients", headers=headers, params={"limit": 2, "offset": 2})).json()

    assert [patient["full_name"] for patient in first["items"]] == ["Ali", "Maryam"]
    assert first["next_offset"] == 2
    assert [patient["full_name"] for patient in second["items"]] == ["Zara"]
    assert second["next_offset"] is None


async def test_search_matches_part_of_a_name_ignoring_case(client, db, headers, receptionist):
    await named_patient(db, receptionist, "Ayesha Khan")
    await named_patient(db, receptionist, "Imran KHANZADA")
    await named_patient(db, receptionist, "Sana Malik")

    page = (await client.get("/reception/patients", headers=headers, params={"search": "khan"})).json()

    assert [patient["full_name"] for patient in page["items"]] == ["Ayesha Khan", "Imran KHANZADA"]


async def test_search_treats_wildcards_as_plain_text(client, db, headers, receptionist):
    await named_patient(db, receptionist, "Ayesha Khan")
    await named_patient(db, receptionist, "100% Sure")

    page = (await client.get("/reception/patients", headers=headers, params={"search": "%"})).json()

    assert [patient["full_name"] for patient in page["items"]] == ["100% Sure"]


async def test_listing_patients_is_not_audited(client, db, headers, receptionist):
    await add_patient(db, receptionist)
    await client.get("/reception/patients", headers=headers)
    assert await audit_entries(db) == []


@pytest.mark.parametrize("params", [{"limit": 101}, {"limit": 0}, {"offset": -1}, {"sort": "phone"}])
async def test_bad_list_parameters_are_refused(client, headers, params):
    assert (await client.get("/reception/patients", headers=headers, params=params)).status_code == 422


# --- open ---


async def test_opening_a_patient_shows_details_and_is_audited(client, db, headers, receptionist):
    patient = await add_patient(db, receptionist)

    response = await client.get(f"/reception/patients/{patient.id}", headers=headers)

    assert response.status_code == 200
    assert response.json()["phone"] == "0300-1234567"
    assert response.json()["date_of_birth"] == "1990-05-14"
    [entry] = await audit_entries(db)
    assert (entry.action, entry.target_type, entry.target_id) == (AuditAction.RECORD_VIEWED, "patient", patient.id)


async def test_unknown_patient_is_not_found(client, headers):
    response = await client.get(f"/reception/patients/{uuid.uuid4()}", headers=headers)
    assert response.status_code == 404
    assert response.json()["error"]["message"] == PATIENT_NOT_FOUND_MESSAGE


# --- correct ---


async def test_correcting_a_patient_changes_only_sent_fields(client, db, headers, receptionist):
    patient = await add_patient(db, receptionist)

    response = await client.patch(f"/reception/patients/{patient.id}", headers=headers, json={"phone": "0321-0000000"})

    assert response.status_code == 200
    assert (response.json()["full_name"], response.json()["phone"]) == ("Ayesha Khan", "0321-0000000")
    await db.refresh(patient)
    assert patient.phone == "0321-0000000"
    [entry] = await audit_entries(db)
    assert (entry.action, entry.target_id) == (AuditAction.RECORD_EDITED, patient.id)


async def test_correction_with_the_same_values_writes_nothing(client, db, headers, receptionist):
    patient = await add_patient(db, receptionist)

    response = await client.patch(f"/reception/patients/{patient.id}", headers=headers, json={"full_name": "Ayesha Khan"})

    assert response.status_code == 200
    assert await audit_entries(db) == []


@pytest.mark.parametrize(
    ("body", "message"), [({}, NOTHING_TO_CHANGE_MESSAGE), ({"phone": None}, EMPTY_FIELD_MESSAGE)]
)
async def test_empty_or_null_correction_is_refused(client, db, headers, receptionist, body, message):
    patient = await add_patient(db, receptionist)
    response = await client.patch(f"/reception/patients/{patient.id}", headers=headers, json=body)
    assert response.status_code == 422
    assert message in field_problem(response)
