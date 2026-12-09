"""Tests for the admin staff-account endpoints on the real app (real Postgres and Redis)."""

import uuid

import httpx2
import pytest

from app.db.models import AuditAction, User, UserRole
from app.schemas.staff import INVALID_EMAIL_MESSAGE
from app.security.passwords import verify_password
from app.services.login_guard import failures_key, lock_key
from app.services.staff import STAFF_NOT_FOUND_MESSAGE
from tests.auth_helpers import bearer, token_for
from tests.db_rows import add_user, audit_entries

pytestmark = pytest.mark.anyio

PASSWORD = "synthetic-password-123"
NEW_STAFF = {"email": "  Dr.Sara@Clinic.Test ", "full_name": "  Dr Sara Ahmed ", "role": "doctor"}


@pytest.fixture
def client(app_client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    return app_client


@pytest.fixture
async def admin(db) -> User:
    return await add_user(db, role=UserRole.ADMIN)


async def create_staff(client, headers, **changes) -> httpx2.Response:
    return await client.post("/admin/staff", headers=headers, json={**NEW_STAFF, **changes})


def problem_fields(response: httpx2.Response) -> list[str]:
    return [problem["field"] for problem in response.json()["error"]["fields"]]


# --- create ---


@pytest.mark.parametrize("role", [UserRole.DOCTOR, UserRole.RECEPTIONIST])
async def test_admin_creates_an_account_with_a_temporary_password(client, db, admin, role):
    response = await create_staff(client, token_for(admin), role=role.value)

    assert response.status_code == 201
    body = response.json()
    account = body["account"]
    assert account["email"] == "dr.sara@clinic.test"
    assert account["full_name"] == "Dr Sara Ahmed"
    assert account["role"] == role.value
    assert account["is_active"] is True
    assert account["must_change_password"] is True
    assert "password_hash" not in account

    user = await db.get(User, account["id"])
    assert verify_password(body["temporary_password"], user.password_hash)


async def test_reply_with_a_temporary_password_is_never_cached(client, admin):
    response = await create_staff(client, token_for(admin))
    assert response.headers["Cache-Control"] == "no-store"


async def test_new_account_logs_in_and_must_choose_a_password(client, admin):
    temporary_password = (await create_staff(client, token_for(admin))).json()["temporary_password"]
    login = await client.post("/auth/login", json={"email": NEW_STAFF["email"], "password": temporary_password})

    assert login.status_code == 200
    assert login.json()["user"]["must_change_password"] is True


async def test_account_creation_is_audited(client, db, admin):
    account_id = (await create_staff(client, token_for(admin))).json()["account"]["id"]

    [entry] = await audit_entries(db)
    assert entry.action == AuditAction.ACCOUNT_CREATED
    assert (entry.user_id, entry.target_type, str(entry.target_id)) == (admin.id, "user", account_id)


async def test_admin_accounts_cannot_be_created(client, admin):
    response = await create_staff(client, token_for(admin), role="admin")
    assert response.status_code == 422
    assert problem_fields(response) == ["body.role"]


@pytest.mark.parametrize("email", ["no-at-sign.test", "two@@clinic.test", "a b@clinic.test", "sara@clinic", "@clinic.test"])
async def test_invalid_email_is_refused(client, admin, email):
    response = await create_staff(client, token_for(admin), email=email)

    assert response.status_code == 422
    assert response.json()["error"]["fields"] == [{"field": "body.email", "problem": f"Value error, {INVALID_EMAIL_MESSAGE}"}]


async def test_blank_name_is_refused(client, admin):
    response = await create_staff(client, token_for(admin), full_name="   ")
    assert response.status_code == 422
    assert problem_fields(response) == ["body.full_name"]


async def test_email_already_in_use_is_a_conflict(client, admin):
    assert (await create_staff(client, token_for(admin))).status_code == 201
    response = await create_staff(client, token_for(admin), email="DR.SARA@clinic.test")

    assert response.status_code == 409
    assert response.json()["error"]["message"] == "An account with this email already exists."


# --- list ---


async def test_list_shows_doctors_then_receptionists_by_name_but_never_admins(client, db, admin):
    receptionist = await add_user(db, role=UserRole.RECEPTIONIST)
    doctor_b = await add_user(db, role=UserRole.DOCTOR)
    doctor_b.full_name = "Dr B"
    doctor_a = await add_user(db, role=UserRole.DOCTOR)
    doctor_a.full_name = "Dr A"
    await db.flush()

    response = await client.get("/admin/staff", headers=token_for(admin))

    assert response.status_code == 200
    ids = [item["account"]["id"] for item in response.json()]
    assert ids == [str(doctor_a.id), str(doctor_b.id), str(receptionist.id)]


async def test_list_shows_how_long_a_login_stays_locked(client, db, redis, admin):
    locked = await add_user(db)
    free = await add_user(db)
    await redis.set(lock_key(locked.email), "1", ex=600)

    items = {item["account"]["id"]: item for item in (await client.get("/admin/staff", headers=token_for(admin))).json()}

    assert 590 <= items[str(locked.id)]["locked_seconds"] <= 600
    assert items[str(free.id)]["locked_seconds"] == 0
    assert "password_hash" not in items[str(free.id)]["account"]


# --- disable and enable ---


async def test_disable_blocks_the_account_at_once(client, db, admin):
    doctor = await add_user(db, password=PASSWORD)
    doctor_headers = token_for(doctor)

    response = await client.post(f"/admin/staff/{doctor.id}/disable", headers=token_for(admin))

    assert response.status_code == 200
    assert response.json()["is_active"] is False
    assert (await client.get("/auth/me", headers=doctor_headers)).status_code == 401
    login = await client.post("/auth/login", json={"email": doctor.email, "password": PASSWORD})
    assert login.status_code == 401


async def test_enable_lets_the_person_log_in_again_but_old_tokens_stay_dead(client, db, admin):
    doctor = await add_user(db, password=PASSWORD)
    old_headers = bearer((await client.post("/auth/login", json={"email": doctor.email, "password": PASSWORD})).json()["access_token"])
    await client.post(f"/admin/staff/{doctor.id}/disable", headers=token_for(admin))

    response = await client.post(f"/admin/staff/{doctor.id}/enable", headers=token_for(admin))

    assert response.status_code == 200
    assert response.json()["is_active"] is True
    assert (await client.get("/auth/me", headers=old_headers)).status_code == 401
    assert (await client.post("/auth/login", json={"email": doctor.email, "password": PASSWORD})).status_code == 200


async def test_disable_and_enable_are_audited_once_each(client, db, admin):
    doctor = await add_user(db)
    for path in ("disable", "disable", "enable", "enable"):  # repeating a state changes nothing
        assert (await client.post(f"/admin/staff/{doctor.id}/{path}", headers=token_for(admin))).status_code == 200

    entries = await audit_entries(db)
    assert [entry.action for entry in entries] == [AuditAction.ACCOUNT_DISABLED, AuditAction.ACCOUNT_ENABLED]
    assert all((entry.user_id, entry.target_id) == (admin.id, doctor.id) for entry in entries)


# --- reset password ---


async def test_reset_gives_a_temporary_password_and_ends_old_logins(client, db, redis, admin):
    doctor = await add_user(db, password=PASSWORD)
    doctor_headers = token_for(doctor)
    await redis.set(lock_key(doctor.email), "1", ex=600)

    response = await client.post(f"/admin/staff/{doctor.id}/reset-password", headers=token_for(admin))

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    temporary_password = response.json()["temporary_password"]
    assert (await client.get("/auth/me", headers=doctor_headers)).status_code == 401
    assert (await client.post("/auth/login", json={"email": doctor.email, "password": PASSWORD})).status_code == 401
    login = await client.post("/auth/login", json={"email": doctor.email, "password": temporary_password})
    assert login.status_code == 200
    assert login.json()["user"]["must_change_password"] is True


async def test_reset_is_audited_without_the_password(client, db, admin):
    doctor = await add_user(db)
    await client.post(f"/admin/staff/{doctor.id}/reset-password", headers=token_for(admin))

    [entry] = await audit_entries(db)
    assert (entry.action, entry.user_id, entry.target_id) == (AuditAction.PASSWORD_RESET, admin.id, doctor.id)


# --- unlock ---


async def test_unlock_ends_the_lock_and_forgets_failures(client, db, redis, admin):
    receptionist = await add_user(db, role=UserRole.RECEPTIONIST, password=PASSWORD)
    await redis.set(lock_key(receptionist.email), "1", ex=600)
    await redis.set(failures_key(receptionist.email), "2", ex=600)

    response = await client.post(f"/admin/staff/{receptionist.id}/unlock", headers=token_for(admin))

    assert response.status_code == 204
    assert await redis.exists(lock_key(receptionist.email), failures_key(receptionist.email)) == 0
    login = await client.post("/auth/login", json={"email": receptionist.email, "password": PASSWORD})
    assert login.status_code == 200
    assert AuditAction.ACCOUNT_UNLOCKED in [entry.action for entry in await audit_entries(db)]


# --- accounts admin may not touch ---

ACCOUNT_ACTIONS = ["disable", "enable", "reset-password", "unlock"]


@pytest.mark.parametrize("action", ACCOUNT_ACTIONS)
async def test_admin_accounts_look_like_unknown_accounts(client, db, admin, action):
    other_admin = await add_user(db, role=UserRole.ADMIN)
    for account_id in (other_admin.id, admin.id, uuid.uuid4()):
        response = await client.post(f"/admin/staff/{account_id}/{action}", headers=token_for(admin))
        assert response.status_code == 404
        assert response.json()["error"]["message"] == STAFF_NOT_FOUND_MESSAGE
    assert other_admin.is_active and admin.is_active


async def test_malformed_account_id_is_refused(client, admin):
    response = await client.post("/admin/staff/not-a-uuid/disable", headers=token_for(admin))
    assert response.status_code == 422


# --- who may call ---

ADMIN_ROUTES = [
    ("POST", "/admin/staff"),
    ("GET", "/admin/staff"),
    *[("POST", f"/admin/staff/{{id}}/{action}") for action in ACCOUNT_ACTIONS],
    ("GET", "/admin/audit-log"),
]


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
@pytest.mark.parametrize("role", [UserRole.DOCTOR, UserRole.RECEPTIONIST])
async def test_only_admin_may_use_admin_routes(client, db, role, method, path):
    staff = await add_user(db, role=role)
    target = await add_user(db)
    response = await client.request(method, path.format(id=target.id), headers=token_for(staff), json=NEW_STAFF)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"
    assert target.is_active
    assert await audit_entries(db) == []


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
async def test_admin_routes_need_a_login(client, method, path):
    url = path.format(id=uuid.uuid4())
    assert (await client.request(method, url, json=NEW_STAFF)).status_code == 401
    assert (await client.request(method, url, headers=bearer("not.a.token"), json=NEW_STAFF)).status_code == 401
