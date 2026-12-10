"""Whole-app access tests. The routes are read from the app itself, so a new endpoint is checked automatically.

The list comes from the app's OpenAPI description (the same list the /docs page shows), a public format.

1. Every route must belong to a known area (public, any signed-in staff, admin, reception, doctor or patient).
2. Every area route refuses every other role (403), callers without a login (401), and anyone who still
   has to replace a temporary password.
3. Reception and admin replies can never contain medical fields: checked in the API description (every
   reply model) and in real replies built on top of an intake with a transcript and an AI summary.
4. Patient routes open only with a working intake link: staff logins never open them, and a patient link never
   opens a staff route. Patient replies never contain identity details, ids or secrets.
"""

import re
import uuid
from datetime import timedelta
from typing import Any

import httpx2
import pytest

from app.db.models import IntakeSession, UserRole
from app.main import app
from tests.auth_helpers import bearer, intake_header, token_for
from tests.db_rows import (
    AI_DRAFT,
    VISIT_START,
    add_intake,
    add_patient_link,
    add_summary,
    add_user,
    add_visit,
    audit_entries,
)

pytestmark = pytest.mark.anyio

PUBLIC_PATHS = frozenset({"/health", "/auth/login"})
SIGNED_IN_PATHS = frozenset({"/auth/me", "/auth/refresh", "/auth/change-password", "/auth/logout"})
AREA_ROLES = {"/admin": UserRole.ADMIN, "/reception": UserRole.RECEPTIONIST, "/doctor": UserRole.DOCTOR}
PATIENT_AREA = "/patient"

# Names that would mean medical content (or intake secrets) reached a reply
MEDICAL_FIELDS = frozenset(
    {
        "transcript",
        "agent_state",
        "answers",
        "emergency_detected_at",
        "content",
        "ai_draft",
        "ai_model",
        "summary",
        "overview",
        "unanswered",
        "flags",
        "end_reason",
        "medicines",
        "changed_fields",
        "consent_given_at",
        "consent_version",
        "language",
        "token_hash",
    }
)
NON_MEDICAL_AREAS = ("/reception", "/admin")
# Names that would mean a patient reply shows identity details, record ids or link secrets
PATIENT_FORBIDDEN_FIELDS = MEDICAL_FIELDS - {"consent_version", "language"} | {
    "id",
    "patient_id",
    "doctor_id",
    "appointment_id",
    "intake_id",
    "full_name",
    "patient_name",
    "phone",
    "date_of_birth",
    "patient_date_of_birth",
    "token",
}
TRANSCRIPT = [{"role": "patient", "text": "Sir mein dard hai"}]
PATH_PARAMETER = re.compile(r"\{[^}]+\}")


def area_of(path: str) -> str | None:
    """The area prefix a path belongs to, if any."""
    return next((prefix for prefix in AREA_ROLES if path.startswith(f"{prefix}/")), None)


def app_routes() -> list[tuple[str, str]]:
    """(method, path) of every endpoint in the app's API description."""
    return [
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    ]


AREA_ROUTES = [(method, path, AREA_ROLES[area_of(path)]) for method, path in app_routes() if area_of(path)]
PATIENT_ROUTES = [(method, path) for method, path in app_routes() if path.startswith(f"{PATIENT_AREA}/")]
STAFF_ROUTES = [(method, path) for method, path, _role in AREA_ROUTES] + [
    (method, path) for method, path in app_routes() if path in SIGNED_IN_PATHS
]
REFUSED_CASES = [
    pytest.param(method, path, role, id=f"{role.value} {method} {path}")
    for method, path, allowed in AREA_ROUTES
    for role in UserRole
    if role is not allowed
]


def with_random_ids(path: str) -> str:
    return PATH_PARAMETER.sub(lambda _match: str(uuid.uuid4()), path)


@pytest.fixture
def client(app_client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    return app_client


# --- 1. every route is accounted for ---


def test_every_route_belongs_to_a_known_area():
    unknown = [
        (method, path)
        for method, path in app_routes()
        if path not in PUBLIC_PATHS | SIGNED_IN_PATHS and area_of(path) is None and (method, path) not in PATIENT_ROUTES
    ]
    assert unknown == []


def test_every_area_has_routes():
    # Guards the tests below: an empty route list would make them pass without checking anything
    assert {role for _method, _path, role in AREA_ROUTES} == set(AREA_ROLES.values())
    assert PATIENT_ROUTES


# --- 2. roles, logins and temporary passwords ---


@pytest.mark.parametrize(("method", "path", "role"), REFUSED_CASES)
async def test_each_role_is_refused_outside_its_own_area(client, db, method, path, role):
    caller = await add_user(db, role=role)

    response = await client.request(method, with_random_ids(path), headers=token_for(caller), json={})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"
    assert await audit_entries(db) == []


@pytest.mark.parametrize(("method", "path", "role"), AREA_ROUTES)
async def test_area_routes_need_a_valid_login(client, method, path, role):
    url = with_random_ids(path)
    assert (await client.request(method, url, json={})).status_code == 401
    assert (await client.request(method, url, headers=bearer("not.a.token"), json={})).status_code == 401


@pytest.mark.parametrize(("method", "path", "role"), AREA_ROUTES)
async def test_area_routes_wait_for_a_temporary_password_to_be_replaced(client, db, method, path, role):
    caller = await add_user(db, role=role)
    caller.must_change_password = True
    await db.flush()

    response = await client.request(method, with_random_ids(path), headers=token_for(caller), json={})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "password_change_required"


# --- 3. no medical fields for reception and admin ---


def property_names(schema: dict[str, Any], components: dict[str, Any], seen: set[str]) -> set[str]:
    """Every property name inside an OpenAPI schema, following $ref links into named models."""
    if ref := schema.get("$ref"):
        name = ref.rsplit("/", 1)[-1]
        if name in seen:
            return set()
        seen.add(name)
        return property_names(components[name], components, seen)
    names = set(schema.get("properties", {}))
    children = [
        *schema.get("properties", {}).values(),
        *[schema[key] for key in ("items", "additionalProperties") if isinstance(schema.get(key), dict)],
        *[part for key in ("anyOf", "allOf", "oneOf") for part in schema.get(key, [])],
    ]
    for child in children:
        names |= property_names(child, components, seen)
    return names


def json_schemas(operation: dict[str, Any]) -> list[dict[str, Any]]:
    """The request body schema and every reply schema of one OpenAPI operation."""
    bodies = [operation.get("requestBody", {}), *operation.get("responses", {}).values()]
    return [body["content"]["application/json"]["schema"] for body in bodies if "application/json" in body.get("content", {})]


def area_property_names(area: str) -> set[str]:
    """Every property name in the request and reply models of an area's endpoints."""
    description = app.openapi()
    components = description["components"]["schemas"]
    return {
        name
        for path, operations in description["paths"].items()
        if path.startswith(f"{area}/")
        for operation in operations.values()
        for schema in json_schemas(operation)
        for name in property_names(schema, components, set())
    }


@pytest.mark.parametrize("area", NON_MEDICAL_AREAS)
def test_no_reply_model_in_the_area_has_a_medical_field(area):
    found = area_property_names(area)
    assert found, "the area should have models to check"
    assert found & MEDICAL_FIELDS == set()


async def test_real_reception_replies_never_show_intake_content(client, db):
    receptionist = await add_user(db, role=UserRole.RECEPTIONIST)
    doctor, patient, appointment = await add_visit(db)
    intake: IntakeSession = await add_intake(db, appointment)
    intake.transcript = TRANSCRIPT
    intake.emergency_detected_at = EMERGENCY_TIME
    await db.flush()
    await add_summary(db, intake)
    headers = token_for(receptionist)
    day = {"start": VISIT_START.replace(hour=0).isoformat(), "end": VISIT_START.replace(hour=23).isoformat()}

    replies = [
        await client.get("/reception/appointments", headers=headers, params=day),
        await client.get(f"/reception/patients/{patient.id}", headers=headers),
        await client.get("/reception/patients", headers=headers),
        await client.post(f"/reception/appointments/{appointment.id}/intake-link", headers=headers),
        await client.post(f"/reception/appointments/{appointment.id}/complete", headers=headers),
    ]

    for reply in replies:
        assert reply.status_code == 200
        text = reply.text
        assert not any(f'"{field}"' in text for field in MEDICAL_FIELDS)
        assert TRANSCRIPT[0]["text"] not in text
        assert not any(str(value) in text for value in AI_DRAFT.values())
        assert EMERGENCY_TIME.isoformat()[:16] not in text  # the flag is a yes/no, never the time
    assert replies[0].json()[0]["intake_status"] == "pending"
    assert replies[0].json()[0]["needs_attention"] is True


EMERGENCY_TIME = VISIT_START - timedelta(minutes=7)


# --- 4. patient routes: only a working link opens them ---


def refused_link(response: httpx2.Response) -> bool:
    return response.status_code == 401 and response.json()["error"]["code"] == "intake_link_invalid"


@pytest.mark.parametrize(("method", "path"), PATIENT_ROUTES)
async def test_patient_routes_need_a_link(client, method, path):
    assert refused_link(await client.request(method, path, json={}))


@pytest.mark.parametrize("role", list(UserRole))
@pytest.mark.parametrize(("method", "path"), PATIENT_ROUTES)
async def test_staff_logins_never_open_patient_routes(client, db, method, path, role):
    caller = await add_user(db, role=role)
    staff_token = token_for(caller)["Authorization"].removeprefix("Bearer ")

    as_login = await client.request(method, path, headers=token_for(caller), json={})
    as_link = await client.request(method, path, headers=intake_header(staff_token), json={})

    assert refused_link(as_login)
    assert refused_link(as_link)
    assert await audit_entries(db) == []


@pytest.mark.parametrize(("method", "path"), STAFF_ROUTES)
async def test_a_patient_link_never_opens_a_staff_route(client, db, method, path):
    _intake, token = await add_patient_link(db)
    url = with_random_ids(path)

    with_link_header = await client.request(method, url, headers=intake_header(token), json={})
    as_bearer = await client.request(method, url, headers=bearer(token), json={})

    assert with_link_header.status_code == 401
    assert as_bearer.status_code == 401
    assert await audit_entries(db) == []


def test_no_patient_reply_model_has_identity_ids_or_secrets():
    found = area_property_names(PATIENT_AREA)
    assert found, "the patient area should have models to check"
    assert found & PATIENT_FORBIDDEN_FIELDS == set()
