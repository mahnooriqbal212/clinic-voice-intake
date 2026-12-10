"""Database errors reach users as clear messages, and nothing from Postgres leaks into replies or logs."""

import logging
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import exc as sa_exc
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db.base import Base
from sqlalchemy.orm.exc import StaleDataError

from app.db.ddl import TRIGGERS_BY_TABLE
from app.db.errors import (
    DATABASE_UNAVAILABLE,
    KNOWN_RULE_ERRORS,
    register_database_error_handler,
    translate_database_error,
)
from app.db.models import UserRole
from app.db.models.appointment import NO_OVERLAP_RULE
from app.errors import BadRequestError, ConflictError, ServiceUnavailableError, register_error_handlers
from app.services.appointments import CHOOSE_A_DOCTOR
from app.services.summaries import CHANGED_ELSEWHERE_MESSAGE, SUMMARY_APPROVED_MESSAGE
from tests.db_rows import (
    VISIT_START,
    add_appointment,
    add_approved_summary,
    add_intake,
    add_patient,
    add_user,
    add_visit,
    database_error,
)

LEAKED_DETAIL = "DETAIL: Key (doctor_id)=(4f1c-secret-id) conflicts with existing key"
FAKE_SECRET = "FAKE-DB-PASSWORD"


# --- Real Postgres errors are translated ---


@pytest.mark.anyio
async def test_double_booking_becomes_a_clear_conflict(db):
    doctor, patient, _ = await add_visit(db)
    error = await database_error(db, lambda: add_appointment(db, patient, doctor, VISIT_START + timedelta(minutes=5)))
    user_error = translate_database_error(error)
    assert isinstance(user_error, ConflictError)
    assert user_error.message == "That time is already booked for this doctor."


@pytest.mark.anyio
async def test_non_doctor_on_an_appointment_becomes_please_choose_a_doctor(db):
    receptionist = await add_user(db, UserRole.RECEPTIONIST)
    patient = await add_patient(db, created_by=receptionist)
    error = await database_error(db, lambda: add_appointment(db, patient, receptionist))
    user_error = translate_database_error(error)
    assert isinstance(user_error, BadRequestError)
    assert user_error.message == CHOOSE_A_DOCTOR


@pytest.mark.anyio
async def test_duplicate_staff_email_becomes_a_clear_conflict(db):
    insert = text(
        "INSERT INTO users (email, password_hash, full_name, role) VALUES ('sara@clinic.test', 'x', 'Dr Sara', 'doctor')"
    )
    await db.execute(insert)
    error = await database_error(db, lambda: db.execute(insert))
    assert translate_database_error(error).message == "An account with this email already exists."


@pytest.mark.anyio
async def test_second_intake_for_one_visit_becomes_a_clear_conflict(db):
    _, _, appointment = await add_visit(db)
    await add_intake(db, appointment)
    error = await database_error(db, lambda: add_intake(db, appointment))
    translated = translate_database_error(error)
    assert (translated.status_code, translated.message) == (
        409,
        "A link was just made for this visit by someone else. Please refresh and try again.",
    )


@pytest.mark.anyio
async def test_an_unexpected_rule_is_not_given_a_friendly_message(db):
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment)
    error = await database_error(
        db, lambda: db.execute(text("UPDATE intake_sessions SET status = 'in_progress' WHERE id = :id"), {"id": intake.id})
    )
    assert translate_database_error(error) is None  # becomes a 500 with a reference number


@pytest.mark.anyio
async def test_a_database_that_cannot_be_reached_becomes_503():
    closed_port = "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none"
    engine = create_async_engine(closed_port, poolclass=NullPool, connect_args={"connect_timeout": 2})
    with pytest.raises(sa_exc.OperationalError) as caught:
        async with engine.connect():
            pass
    await engine.dispose()
    user_error = translate_database_error(caught.value)
    assert isinstance(user_error, ServiceUnavailableError)
    assert user_error.message == DATABASE_UNAVAILABLE


@pytest.mark.anyio
async def test_changing_an_approved_summary_becomes_a_clear_conflict(db):
    summary = await add_approved_summary(db)
    error = await database_error(
        db, lambda: db.execute(text("UPDATE summaries SET content = 'x' WHERE id = :id"), {"id": summary.id})
    )
    translated = translate_database_error(error)
    assert (translated.status_code, translated.message) == (409, SUMMARY_APPROVED_MESSAGE)


def test_a_save_from_an_old_copy_becomes_a_clear_conflict():
    translated = translate_database_error(StaleDataError("UPDATE matched 0 rows"))
    assert (translated.status_code, translated.message) == (409, CHANGED_ELSEWHERE_MESSAGE)


def test_no_free_connection_in_time_becomes_503():
    assert isinstance(translate_database_error(sa_exc.TimeoutError()), ServiceUnavailableError)


def test_every_known_rule_name_exists_in_the_database_design():
    names = {constraint.name for table in Base.metadata.tables.values() for constraint in table.constraints}
    trigger_sql = "".join(statement for statements in TRIGGERS_BY_TABLE.values() for statement in statements)
    for rule in KNOWN_RULE_ERRORS:
        assert rule in names or f"CONSTRAINT = '{rule}'" in trigger_sql, rule


# --- The handler: correct replies, nothing leaked ---


class FakeDiagnostics:
    def __init__(self, constraint_name: str | None) -> None:
        self.constraint_name = constraint_name


class FakePostgresError(Exception):
    """Stands in for psycopg's error: a message with a DETAIL line, a code and a rule name."""

    def __init__(self, constraint_name: str | None, sqlstate: str) -> None:
        super().__init__(f"refused. {LEAKED_DETAIL} password={FAKE_SECRET}")
        self.diag = FakeDiagnostics(constraint_name)
        self.sqlstate = sqlstate


def integrity_error(constraint_name: str | None) -> sa_exc.IntegrityError:
    return sa_exc.IntegrityError("INSERT ...", None, FakePostgresError(constraint_name, "23P01"))


def build_test_app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    register_database_error_handler(app)

    @app.post("/appointments")
    def book_overlapping():
        raise integrity_error(NO_OVERLAP_RULE)

    @app.post("/appointments/{appointment_id}/unknown")
    def break_unknown_rule(appointment_id: str):
        raise integrity_error("some_other_rule")

    @app.get("/patients")
    def database_down():
        raise sa_exc.OperationalError("SELECT ...", None, FakePostgresError(None, "08006"))

    return app


@pytest.fixture
def client() -> TestClient:
    return TestClient(build_test_app(), raise_server_exceptions=False)


def assert_nothing_leaked(text_to_check: str) -> None:
    assert LEAKED_DETAIL not in text_to_check
    assert FAKE_SECRET not in text_to_check
    assert "4f1c-secret-id" not in text_to_check


def test_known_rule_gets_its_message_and_status(client, caplog):
    with caplog.at_level(logging.INFO):
        response = client.post("/appointments")
    assert response.status_code == 409
    assert response.json() == {
        "error": {"code": "conflict", "message": "That time is already booked for this doctor."}
    }
    assert NO_OVERLAP_RULE in caplog.text
    assert_nothing_leaked(response.text + caplog.text)


def test_database_down_gets_503(client, caplog):
    response = client.get("/patients")
    assert response.status_code == 503
    assert response.json()["error"]["message"] == DATABASE_UNAVAILABLE
    assert "GET /patients" in caplog.text
    assert_nothing_leaked(response.text + caplog.text)


def test_unknown_database_error_gets_500_with_a_reference(client, caplog):
    response = client.post("/appointments/abc-123/unknown")
    body = response.json()["error"]
    assert response.status_code == 500
    assert body["reference"] in caplog.text  # the user's number matches the private log line
    assert "code=23P01 rule=some_other_rule" in caplog.text
    assert "abc-123" not in caplog.text  # the route pattern is logged, not the real id
    assert_nothing_leaked(response.text + caplog.text)
