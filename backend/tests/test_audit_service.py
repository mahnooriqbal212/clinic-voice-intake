"""Tests for writing audit entries (real Postgres)."""

import uuid

import pytest

from app.db.models import ActorRole, AuditAction, UserRole
from app.services.audit import actor_role_for, record_audit, record_staff_action
from tests.db_rows import add_user, audit_entries

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("role", list(UserRole))
async def test_every_staff_role_has_an_audit_role(db, role):
    user = await add_user(db, role=role)
    assert actor_role_for(user).value == role.value


async def test_staff_action_records_who_did_what(db):
    doctor = await add_user(db, role=UserRole.DOCTOR)
    target_id = uuid.uuid4()
    record_staff_action(db, doctor, AuditAction.RECORD_VIEWED, target_type="summary", target_id=target_id)
    await db.flush()

    [entry] = await audit_entries(db)
    assert (entry.user_id, entry.actor_role, entry.action) == (doctor.id, ActorRole.DOCTOR, AuditAction.RECORD_VIEWED)
    assert (entry.target_type, entry.target_id) == ("summary", target_id)
    assert entry.created_at is not None


async def test_entry_without_a_user(db):
    record_audit(db, AuditAction.LOGIN_FAILED, ActorRole.SYSTEM)
    await db.flush()

    [entry] = await audit_entries(db)
    assert entry.user_id is None
    assert entry.actor_role == ActorRole.SYSTEM


async def test_entry_is_rolled_back_with_its_action(db):
    async with db.begin_nested() as savepoint:
        record_audit(db, AuditAction.LOGOUT, ActorRole.SYSTEM)
        await db.flush()
        await savepoint.rollback()

    assert await audit_entries(db) == []
