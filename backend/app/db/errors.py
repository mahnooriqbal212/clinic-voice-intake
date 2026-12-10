"""Turn database errors into clear, safe replies.

Known database rules are recognised by their constraint name and get a friendly message. A database that is
down, too slow or out of free connections gets a 503. Everything else is a 500 with a reference number.
Postgres's own error text is never sent to users or written to logs, because its DETAIL line can contain
ids, emails, token hashes or appointment times.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import exc as sa_exc
from sqlalchemy.orm.exc import StaleDataError

from app.db.ddl import APPROVED_SUMMARY_LOCK_NAME, DOCTOR_CHECK_NAME
from app.db.models.appointment import NO_OVERLAP_RULE
from app.errors import (
    AppError,
    BadRequestError,
    ConflictError,
    ServiceUnavailableError,
    describe_route,
    handle_app_error,
    internal_error_response,
    new_reference,
)
from app.services.appointments import CHOOSE_A_DOCTOR
from app.services.summaries import CHANGED_ELSEWHERE_MESSAGE, SUMMARY_APPROVED_MESSAGE

logger = logging.getLogger(__name__)

DATABASE_UNAVAILABLE = "The database is not available right now. Please try again shortly."
EMAIL_UNIQUE_RULE = "uq_users_email"  # name given by the naming convention in app/db/base.py
ONE_INTAKE_PER_VISIT_RULE = "uq_intake_sessions_appointment_id"  # two links made for one visit at the same moment

# Constraint or trigger name -> the error the user sees
KNOWN_RULE_ERRORS: dict[str, tuple[type[AppError], str]] = {
    DOCTOR_CHECK_NAME: (BadRequestError, CHOOSE_A_DOCTOR),
    NO_OVERLAP_RULE: (ConflictError, "That time is already booked for this doctor."),
    EMAIL_UNIQUE_RULE: (ConflictError, "An account with this email already exists."),
    ONE_INTAKE_PER_VISIT_RULE: (
        ConflictError,
        "A link was just made for this visit by someone else. Please refresh and try again.",
    ),
    APPROVED_SUMMARY_LOCK_NAME: (ConflictError, SUMMARY_APPROVED_MESSAGE),
}

# Connection lost or refused, statement timeout, deadlock, or no free connection in the pool in time
UNAVAILABLE_ERRORS = (
    sa_exc.OperationalError,
    sa_exc.InterfaceError,
    sa_exc.DisconnectionError,
    sa_exc.TimeoutError,
)


def constraint_name(error: sa_exc.SQLAlchemyError) -> str | None:
    """The name of the database rule that refused the change, if Postgres reported one."""
    diagnostics = getattr(getattr(error, "orig", None), "diag", None)
    return getattr(diagnostics, "constraint_name", None)


def postgres_error_code(error: sa_exc.SQLAlchemyError) -> str | None:
    """Postgres's five-character error code (SQLSTATE), for example 23505 for a duplicate value."""
    return getattr(getattr(error, "orig", None), "sqlstate", None)


def translate_database_error(error: sa_exc.SQLAlchemyError) -> AppError | None:
    """Return the error the user should see, or None when it is not a known, expected case."""
    if isinstance(error, UNAVAILABLE_ERRORS):
        return ServiceUnavailableError(DATABASE_UNAVAILABLE)
    if isinstance(error, StaleDataError):  # the row's revision changed between reading and saving
        return ConflictError(CHANGED_ELSEWHERE_MESSAGE)
    known = KNOWN_RULE_ERRORS.get(constraint_name(error) or "")
    if known is None:
        return None
    error_class, message = known
    return error_class(message)


def describe_safely(error: sa_exc.SQLAlchemyError) -> str:
    """Error type, Postgres code and rule name only: never the message text or its DETAIL."""
    original = getattr(error, "orig", None) or error
    return f"{type(original).__name__} code={postgres_error_code(error)} rule={constraint_name(error)}"


async def handle_database_error(request: Request, exc: sa_exc.SQLAlchemyError) -> JSONResponse:
    """Reply to any database error with a clear message, logging only safe facts."""
    route = describe_route(request)
    user_error = translate_database_error(exc)
    if user_error is None:
        reference = new_reference()
        logger.error("Unexpected database error %s on %s: %s", reference, route, describe_safely(exc))
        return internal_error_response(reference)
    if isinstance(user_error, ServiceUnavailableError):
        logger.error("Database unavailable on %s: %s", route, describe_safely(exc))
    else:
        logger.info("Database rule refused a change on %s: %s", route, describe_safely(exc))
    return await handle_app_error(request, user_error)


def register_database_error_handler(app: FastAPI) -> None:
    """Connect the database error handler to the app."""
    app.add_exception_handler(sa_exc.SQLAlchemyError, handle_database_error)
