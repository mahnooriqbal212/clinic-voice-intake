"""Application error types and the handlers that turn every error into a safe JSON reply.

Every error reply has the same shape:
    {"error": {"code": "not_found", "message": "Patient not found."}}
Users never see stack traces, secrets or the values they sent.
"""

import logging
import uuid
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class AppError(Exception):
    """Base class for every expected error in the app."""

    status_code: int = HTTPStatus.INTERNAL_SERVER_ERROR
    code: str = "internal_error"
    message: str = "Something went wrong. Please try again."
    headers: dict[str, str] | None = None  # extra reply headers, for example WWW-Authenticate on a 401

    def __init__(self, message: str | None = None, headers: dict[str, str] | None = None) -> None:
        """Use the given message, or the class's default one. Given headers are added to the class's own."""
        self.message = message or self.message
        self.headers = {**(type(self).headers or {}), **(headers or {})} or None
        super().__init__(self.message)

    def to_dict(self) -> dict[str, dict[str, str]]:
        """Build the JSON body sent to the user."""
        return {"error": {"code": self.code, "message": self.message}}


class BadRequestError(AppError):
    """The request makes no sense, for example an end date before the start date."""

    status_code = HTTPStatus.BAD_REQUEST
    code = "bad_request"
    message = "The request is not valid."


class UnauthorizedError(AppError):
    """We do not know who you are: missing, wrong or expired login."""

    status_code = HTTPStatus.UNAUTHORIZED
    code = "unauthorized"
    message = "Please log in again."
    headers = {"WWW-Authenticate": "Bearer"}  # tells the client a Bearer token is expected (HTTP standard)


class ForbiddenError(AppError):
    """We know who you are, but you may not do this."""

    status_code = HTTPStatus.FORBIDDEN
    code = "forbidden"
    message = "You do not have permission to do this."


class PasswordChangeRequiredError(ForbiddenError):
    """The account still uses a temporary password; its own code lets the app show the change screen."""

    code = "password_change_required"
    message = "Please choose a new password before continuing."


class ConsentRequiredError(ForbiddenError):
    """The patient has not accepted the consent yet; its own code lets the app show the consent screen."""

    code = "consent_required"
    message = "Please read and accept the consent before continuing."


class IntakeLinkError(AppError):
    """A patient link that is unknown, expired, finished or closed. Every case gets this same reply.

    Not a subclass of UnauthorizedError: a patient link is not a Bearer login, so no WWW-Authenticate header.
    """

    status_code = HTTPStatus.UNAUTHORIZED
    code = "intake_link_invalid"
    message = (
        "This link is no longer active. If you have already answered, there is nothing more to do. "
        "Otherwise, please ask the clinic for a new link."
    )


class NotFoundError(AppError):
    """The thing you asked for does not exist (or you may not know it exists)."""

    status_code = HTTPStatus.NOT_FOUND
    code = "not_found"
    message = "We could not find what you asked for."


class SummaryNotReadyError(NotFoundError):
    """The visit is the doctor's own, but its intake has not finished, so there is no summary yet."""

    code = "summary_not_ready"
    message = "The patient has not finished the intake yet."


class ConversationNotFoundError(NotFoundError):
    """The visit is the doctor's own, but there is no conversation to show (not started, or withdrawn)."""

    code = "conversation_not_found"
    message = "There is no conversation to show for this visit yet."


class ConflictError(AppError):
    """The request clashes with existing data, for example an email that is already used."""

    status_code = HTTPStatus.CONFLICT
    code = "conflict"
    message = "This clashes with existing data."


class TurnInProgressError(ConflictError):
    """The patient's previous message is still being answered."""

    code = "turn_in_progress"
    message = "Your last message is still being answered. Please wait a moment."


VOICE_FALLBACK_MESSAGE = "We could not hear that clearly. Please try again or type your answer."


class AudioInvalidError(BadRequestError):
    """The upload is not a recording we can use (not WAV, damaged, too short or too long)."""

    code = "audio_invalid"
    message = "We could not use this recording. Please record your answer again or type it."


class AudioTooLargeError(AppError):
    """The upload is larger than the size limit; it is refused before being read in full."""

    status_code = HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    code = "audio_too_large"
    message = "This recording is too long. Please give a shorter answer or type it."


class VoiceNotUnderstoodError(AppError):
    """The recording was fine, but no words could be heard in it (for example only silence)."""

    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    code = "voice_not_understood"
    message = VOICE_FALLBACK_MESSAGE


class TooManyRequestsError(AppError):
    """Too many tries in a short time (rate limit or login lock)."""

    status_code = HTTPStatus.TOO_MANY_REQUESTS
    code = "too_many_requests"
    message = "Too many attempts. Please wait a little and try again."


class ServiceUnavailableError(AppError):
    """An outside service (database, Redis, Groq, OpenAI, Pinecone) is down or too slow."""

    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    code = "service_unavailable"
    message = "This service is busy right now. Please try again in a moment."


class VoiceUnavailableError(ServiceUnavailableError):
    """Speech-to-text failed or took too long. Typing an answer still works."""

    code = "voice_unavailable"
    message = VOICE_FALLBACK_MESSAGE


def build_error_body(code: str, message: str, **extra: Any) -> dict[str, dict[str, Any]]:
    """Build the standard error JSON body."""
    return {"error": {"code": code, "message": message, **extra}}


def error_response(
    status_code: int, code: str, message: str, headers: dict[str, str] | None = None, **extra: Any
) -> JSONResponse:
    """Build a JSON response in the standard error shape."""
    return JSONResponse(status_code=status_code, content=build_error_body(code, message, **extra), headers=headers)


def describe_route(request: Request) -> str:
    """Name the endpoint as its route pattern (/patients/{id}), so real ids and tokens never reach the logs."""
    route = request.scope.get("route")
    return f"{request.method} {getattr(route, 'path', 'unknown route')}"


def to_field_problem(error: dict[str, Any]) -> dict[str, str]:
    """Turn one validation error into a field name and a problem, leaving out the value that was sent."""
    return {"field": ".".join(str(part) for part in error["loc"]), "problem": error["msg"]}


async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
    """Reply to an expected application error."""
    return error_response(exc.status_code, exc.code, exc.message, headers=exc.headers)


async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Reply to invalid input with the field names and problems only, never the values (they may be passwords or symptoms)."""
    fields = [to_field_problem(error) for error in exc.errors()]
    return error_response(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "validation_error",
        "Some fields are missing or invalid.",
        fields=fields,
    )


async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """Reply to framework errors (unknown address, wrong method) in the standard shape."""
    status = HTTPStatus(exc.status_code)
    code = status.phrase.lower().replace(" ", "_")
    return error_response(status, code, f"{status.phrase}.", headers=exc.headers)


def new_reference() -> str:
    """A short random code that links the user's error message to the matching private log line."""
    return uuid.uuid4().hex[:8]


def internal_error_response(reference: str) -> JSONResponse:
    """The 500 reply: a calm message and the reference number, nothing about what went wrong."""
    return error_response(
        HTTPStatus.INTERNAL_SERVER_ERROR,
        "internal_error",
        f"Something went wrong. Please try again. Reference: {reference}",
        reference=reference,
    )


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Log the full error privately and give the user only a short reference number."""
    reference = new_reference()
    logger.exception("Unexpected error %s on %s", reference, describe_route(request))
    return internal_error_response(reference)


def register_error_handlers(app: FastAPI) -> None:
    """Connect every error handler to the app."""
    app.add_exception_handler(AppError, handle_app_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
