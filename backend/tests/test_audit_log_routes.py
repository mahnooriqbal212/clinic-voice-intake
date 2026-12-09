"""Tests for the admin audit-log reader on the real app (real Postgres)."""

import uuid
from datetime import UTC, datetime, timedelta

import httpx2
import pytest

from app.db.models import ActorRole, AuditAction, User, UserRole
from app.schemas.audit import MAX_PAGE_SIZE
from app.services.audit import record_audit, record_staff_action
from tests.auth_helpers import token_for
from tests.db_rows import add_user

pytestmark = pytest.mark.anyio


@pytest.fixture
def client(app_client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    return app_client


@pytest.fixture
async def admin(db) -> User:
    return await add_user(db, role=UserRole.ADMIN)


async def read_log(client, admin, **params) -> httpx2.Response:
    return await client.get("/admin/audit-log", headers=token_for(admin), params=params)


async def add_logins(db, user: User, count: int) -> None:
    for _ in range(count):
        record_staff_action(db, user, AuditAction.LOGIN_SUCCEEDED)
    await db.flush()


async def test_entries_come_newest_first_with_the_actor_name(client, db, admin):
    doctor = await add_user(db)
    record_staff_action(db, doctor, AuditAction.LOGIN_SUCCEEDED)
    record_staff_action(db, admin, AuditAction.ACCOUNT_DISABLED, target_type="user", target_id=doctor.id)
    await db.flush()

    response = await read_log(client, admin)

    assert response.status_code == 200
    body = response.json()
    assert body["next_before_id"] is None
    newest, oldest = body["items"]
    assert newest["id"] > oldest["id"]
    assert newest["action"] == "account_disabled"
    assert (newest["user_email"], newest["actor_role"], newest["target_id"]) == (admin.email, "admin", str(doctor.id))
    assert (oldest["user_full_name"], oldest["action"]) == (doctor.full_name, "login_succeeded")


async def test_entries_without_a_user_have_no_name(client, db, admin):
    record_audit(db, AuditAction.LOGIN_FAILED, ActorRole.SYSTEM)
    await db.flush()

    [entry] = (await read_log(client, admin)).json()["items"]
    assert (entry["user_id"], entry["user_email"], entry["user_full_name"]) == (None, None, None)
    assert entry["actor_role"] == "system"


async def test_pages_walk_back_through_the_whole_log_without_gaps(client, db, admin):
    await add_logins(db, admin, 5)

    seen, before_id, pages = [], None, 0
    while True:
        params = {"limit": 2} | ({"before_id": before_id} if before_id else {})
        body = (await read_log(client, admin, **params)).json()
        seen += [item["id"] for item in body["items"]]
        pages += 1
        before_id = body["next_before_id"]
        if before_id is None:
            break

    assert pages == 3
    assert seen == sorted(seen, reverse=True)
    assert len(seen) == len(set(seen)) == 5


async def test_page_that_fits_exactly_says_there_is_nothing_older(client, db, admin):
    await add_logins(db, admin, 2)
    assert (await read_log(client, admin, limit=2)).json()["next_before_id"] is None


async def test_filters_by_action_user_and_target(client, db, admin):
    doctor = await add_user(db)
    other = await add_user(db)
    record_staff_action(db, doctor, AuditAction.LOGIN_SUCCEEDED)
    record_staff_action(db, admin, AuditAction.PASSWORD_RESET, target_type="user", target_id=doctor.id)
    record_staff_action(db, admin, AuditAction.PASSWORD_RESET, target_type="user", target_id=other.id)
    await db.flush()

    async def actions(**params) -> list[str]:
        return [item["action"] for item in (await read_log(client, admin, **params)).json()["items"]]

    assert await actions(user_id=str(doctor.id)) == ["login_succeeded"]
    assert await actions(action="password_reset") == ["password_reset", "password_reset"]
    assert await actions(target_type="user", target_id=str(doctor.id)) == ["password_reset"]
    assert await actions(user_id=str(uuid.uuid4())) == []


async def test_filters_by_time(client, db, admin):
    await add_logins(db, admin, 1)
    now = datetime.now(UTC)

    assert len((await read_log(client, admin, since=(now - timedelta(hours=1)).isoformat())).json()["items"]) == 1
    assert (await read_log(client, admin, since=(now + timedelta(hours=1)).isoformat())).json()["items"] == []
    assert (await read_log(client, admin, until=(now - timedelta(hours=1)).isoformat())).json()["items"] == []


@pytest.mark.parametrize(
    "params",
    [
        {"limit": MAX_PAGE_SIZE + 1},
        {"limit": 0},
        {"before_id": 0},
        {"action": "not_an_action"},
        {"since": "2026-12-08T10:00:00"},  # no time zone
        {"since": "2026-12-08T10:00:00+05:00", "until": "2026-12-08T09:00:00+05:00"},
        {"unknown_filter": "x"},
    ],
)
async def test_bad_query_parameters_are_refused(client, admin, params):
    response = await read_log(client, admin, **params)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_reading_the_log_is_not_itself_logged(client, db, admin):
    await read_log(client, admin)
    assert (await read_log(client, admin)).json()["items"] == []


async def test_entries_never_carry_free_text(client, db, admin):
    await add_logins(db, admin, 1)
    [entry] = (await read_log(client, admin)).json()["items"]
    assert set(entry) == {
        "id", "created_at", "action", "actor_role", "user_id", "user_email", "user_full_name", "target_type", "target_id",
    }
