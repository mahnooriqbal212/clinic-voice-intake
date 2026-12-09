"""Tests for the admin staff-account endpoints on the real app (real Postgres and Redis)."""

import httpx2
import pytest

from app.db.models import AuditAction, User, UserRole
from app.schemas.staff import INVALID_EMAIL_MESSAGE
from app.security.passwords import verify_password
from tests.auth_helpers import bearer, token_for
from tests.db_rows import add_user, audit_entries

pytestmark = pytest.mark.anyio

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


# --- who may call ---


@pytest.mark.parametrize("role", [UserRole.DOCTOR, UserRole.RECEPTIONIST])
async def test_only_admin_may_create_accounts(client, db, role):
    staff = await add_user(db, role=role)
    response = await create_staff(client, token_for(staff))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


async def test_creating_accounts_needs_a_login(client):
    assert (await create_staff(client, bearer("not.a.token"))).status_code == 401
    assert (await create_staff(client, {})).status_code == 401
