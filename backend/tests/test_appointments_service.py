"""Tests for the Python appointment checks that give users a clear message."""

import uuid
from datetime import timedelta

import pytest

from app.db.models import UserRole
from app.errors import BadRequestError
from app.services.appointments import CHOOSE_A_DOCTOR, calculate_end_time, ensure_active_doctor
from tests.db_rows import VISIT_START, add_user


@pytest.mark.anyio
async def test_active_doctor_passes(db):
    doctor = await add_user(db)
    await ensure_active_doctor(db, doctor.id)


@pytest.mark.anyio
@pytest.mark.parametrize(("role", "is_active"), [(UserRole.RECEPTIONIST, True), (UserRole.DOCTOR, False)])
async def test_non_doctor_or_disabled_doctor_gets_a_clear_message(db, role, is_active):
    user = await add_user(db, role, is_active)
    with pytest.raises(BadRequestError, match=CHOOSE_A_DOCTOR):
        await ensure_active_doctor(db, user.id)


@pytest.mark.anyio
async def test_unknown_doctor_gets_the_same_message(db):
    with pytest.raises(BadRequestError, match=CHOOSE_A_DOCTOR):
        await ensure_active_doctor(db, uuid.uuid4())


def test_end_time_uses_the_default_length():
    assert calculate_end_time(VISIT_START) == VISIT_START + timedelta(minutes=15)


def test_end_time_uses_the_given_length():
    assert calculate_end_time(VISIT_START, 30) == VISIT_START + timedelta(minutes=30)


@pytest.mark.parametrize("minutes", [-5, 241])
def test_length_outside_the_limits_is_refused(minutes):
    with pytest.raises(BadRequestError, match="between 1 and 240 minutes"):
        calculate_end_time(VISIT_START, minutes)
