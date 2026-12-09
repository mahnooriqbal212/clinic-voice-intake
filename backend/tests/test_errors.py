"""Tests that every error reaches the user in the standard shape, without leaking details."""

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.errors import (
    AppError,
    ConsentRequiredError,
    ForbiddenError,
    IntakeLinkError,
    NotFoundError,
    register_error_handlers,
)

FAKE_SECRET = "FAKE-SECRET-VALUE"
FAKE_PASSWORD = "FAKE-PASSWORD-VALUE"


class LoginForm(BaseModel):
    email: str
    password: str
    age: int


def build_test_app() -> FastAPI:
    """A small app with routes that raise each kind of error."""
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/patients/{patient_id}")
    def get_patient(patient_id: str):
        raise NotFoundError("Patient not found.")

    @app.get("/patients/{patient_id}/notes")
    def crash(patient_id: str):
        raise RuntimeError(f"database password is {FAKE_SECRET}")

    @app.post("/login")
    def login(form: LoginForm):
        return {"ok": True}

    return app


@pytest.fixture
def client() -> TestClient:
    return TestClient(build_test_app(), raise_server_exceptions=False)


def test_app_error_uses_standard_shape(client):
    response = client.get("/patients/p-42")
    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Patient not found."}}


def test_error_without_message_uses_default():
    assert NotFoundError().message == NotFoundError.message


def test_every_error_type_has_a_unique_code():
    codes = [error_type.code for error_type in AppError.__subclasses__()]
    assert len(codes) == len(set(codes))


def test_validation_error_lists_fields_without_values(client):
    response = client.post("/login", json={"password": FAKE_PASSWORD, "age": "abc"})
    body = response.json()["error"]
    assert response.status_code == 422
    assert body["code"] == "validation_error"
    assert {item["field"] for item in body["fields"]} == {"body.email", "body.age"}
    assert FAKE_PASSWORD not in response.text
    assert "abc" not in response.text


def test_unexpected_error_hides_details_and_logs_a_reference(client, caplog):
    with caplog.at_level(logging.ERROR, logger="app.errors"):
        response = client.get("/patients/p-42/notes")
    body = response.json()["error"]
    assert response.status_code == 500
    assert body["code"] == "internal_error"
    assert FAKE_SECRET not in response.text
    assert "Traceback" not in response.text
    assert body["reference"] in caplog.text


def test_logs_use_route_pattern_not_real_ids(client, caplog):
    with caplog.at_level(logging.ERROR, logger="app.errors"):
        client.get("/patients/p-real-id-42/notes")
    assert "GET /patients/{patient_id}/notes" in caplog.text
    assert "p-real-id-42" not in caplog.text


def test_unknown_address_uses_standard_shape(client):
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_wrong_method_keeps_allow_header(client):
    response = client.put("/login")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"
    assert response.headers["allow"] == "POST"


def test_intake_link_error_is_a_401_without_a_bearer_challenge():
    error = IntakeLinkError()
    assert error.status_code == 401
    assert error.code == "intake_link_invalid"
    assert error.headers is None  # a patient link is not a Bearer login


def test_consent_required_is_a_forbidden_error_with_its_own_code():
    error = ConsentRequiredError()
    assert isinstance(error, ForbiddenError)
    assert (error.status_code, error.code) == (403, "consent_required")
