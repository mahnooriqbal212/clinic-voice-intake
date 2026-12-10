"""One client for every backend call.

Every page calls `call_backend()`. It adds the right credential header, waits a limited time, tries once more only
when the connection itself failed (the request never reached the backend, so repeating it is safe), and turns every
failure into an `ApiError` that carries the backend's code and calm message. Nothing here ever shows a stack trace,
a token or a reply body to a user, and nothing is logged except the kind of failure.

The HTTP session is shared by all visitors (it only keeps connections open), so it must never remember anything
about a person: no default headers, no cookies. Credentials are passed on each call.
"""

import logging
from enum import StrEnum
from http import HTTPStatus
from http.cookiejar import DefaultCookiePolicy
from typing import Any, NamedTuple

import requests
import streamlit as st
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from ui.settings import get_settings

logger = logging.getLogger(__name__)

INTAKE_TOKEN_HEADER = "X-Intake-Token"
WAV_MEDIA_TYPE = "audio/wav"
RETRY_AFTER_HEADER = "Retry-After"
CONNECT_RETRIES = 1
RETRY_BACKOFF_SECONDS = 0.3

CONNECTION_FAILED = "connection_failed"
TIMED_OUT = "timed_out"
UNREADABLE_REPLY = "unreadable_reply"
CONNECTION_FAILED_MESSAGE = "We cannot reach the clinic system right now. Please try again in a moment."
TIMED_OUT_MESSAGE = "This is taking longer than usual. Please try again in a moment."
UNREADABLE_REPLY_MESSAGE = "Something went wrong. Please try again."


class Wait(StrEnum):
    """How long a call may take: most calls are quick; a patient answer, a recording and waking the backend take longer."""

    NORMAL = "normal"
    TURN = "turn"
    VOICE = "voice"
    WAKE = "wake"


class FieldProblem(NamedTuple):
    """One problem with one sent field, as the backend names it (never the value that was sent)."""

    field: str
    problem: str


class ApiError(Exception):
    """A backend call that did not succeed, with the backend's error code and user-facing message.

    status is 0 when no reply arrived at all (connection failed or timed out).
    """

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        retry_after: int | None = None,
        fields: tuple[FieldProblem, ...] = (),
    ) -> None:
        super().__init__(code)  # the code only: messages and fields stay out of logs and tracebacks
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after
        self.fields = fields


def timeout_for(wait: Wait) -> tuple[float, float]:
    """(seconds to connect, seconds to wait for the reply) for this kind of call."""
    settings = get_settings()
    reply_seconds = {
        Wait.NORMAL: settings.request_timeout_seconds,
        Wait.TURN: settings.turn_timeout_seconds,
        Wait.VOICE: settings.voice_timeout_seconds,
        Wait.WAKE: settings.wake_timeout_seconds,
    }[wait]
    return settings.connect_timeout_seconds, reply_seconds


def build_http_session() -> requests.Session:
    """A connection pool that retries once on a failed connection only, and never stores cookies."""
    retry = Retry(
        total=CONNECT_RETRIES,
        connect=CONNECT_RETRIES,
        read=0,  # the request may have reached the backend: never send it twice
        status=0,
        other=0,
        redirect=0,
        allowed_methods=None,  # safe for every method, because only failed connections are retried
        backoff_factor=RETRY_BACKOFF_SECONDS,
        raise_on_status=False,
    )
    session = requests.Session()
    session.mount("http://", HTTPAdapter(max_retries=retry))
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))  # accept no cookie from anyone
    return session


@st.cache_resource
def get_http_session() -> requests.Session:
    """The one shared connection pool."""
    return build_http_session()


def send(
    method: str,
    url: str,
    headers: dict[str, str],
    json: Any,
    params: dict[str, Any] | None,
    data: bytes | None,
    timeout: tuple[float, float],
) -> requests.Response:
    """Send one HTTP request. Redirects are not followed, so a credential header can never travel to another address."""
    return get_http_session().request(
        method, url, headers=headers, json=json, params=params, data=data, timeout=timeout, allow_redirects=False
    )


def credential_headers(token: str | None, intake_token: str | None) -> dict[str, str]:
    """A staff login travels as a Bearer token; a patient link as its own header. Never both."""
    if token:
        return {"Authorization": f"Bearer {token}"}
    if intake_token:
        return {INTAKE_TOKEN_HEADER: intake_token}
    return {}


def without_empty_values(params: dict[str, Any] | None) -> dict[str, Any] | None:
    """Query parameters without the ones left empty (None), so the backend uses its defaults."""
    if params is None:
        return None
    return {name: value for name, value in params.items() if value is not None}


def read_retry_after(response: requests.Response) -> int | None:
    """Seconds to wait before trying again, when the backend said so."""
    value = response.headers.get(RETRY_AFTER_HEADER, "")
    return int(value) if value.isdigit() else None


def read_field_problems(details: dict[str, Any]) -> tuple[FieldProblem, ...]:
    """The field problems of a validation reply."""
    fields = details.get("fields")
    if not isinstance(fields, list):
        return ()
    return tuple(
        FieldProblem(str(item.get("field", "")), str(item.get("problem", ""))) for item in fields if isinstance(item, dict)
    )


def fallback_message(status: int) -> str:
    """A calm message for a failed reply that is not in the backend's error shape."""
    if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return "The clinic system had a problem. Please try again in a moment."
    return UNREADABLE_REPLY_MESSAGE


def read_error(response: requests.Response) -> ApiError:
    """Turn a failed reply into an ApiError. The backend's shape is {"error": {"code", "message", ...}}."""
    try:
        details = response.json().get("error")
    except (ValueError, AttributeError):
        details = None
    if not isinstance(details, dict) or not details.get("code"):
        return ApiError(response.status_code, UNREADABLE_REPLY, fallback_message(response.status_code))
    return ApiError(
        status=response.status_code,
        code=str(details["code"]),
        message=str(details.get("message") or fallback_message(response.status_code)),
        retry_after=read_retry_after(response),
        fields=read_field_problems(details),
    )


def read_reply(response: requests.Response) -> Any:
    """The reply's JSON (None for an empty reply), or an ApiError for a failed one."""
    if response.status_code >= HTTPStatus.BAD_REQUEST or response.status_code < HTTPStatus.OK:
        raise read_error(response)
    if response.status_code == HTTPStatus.NO_CONTENT or not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        raise ApiError(response.status_code, UNREADABLE_REPLY, UNREADABLE_REPLY_MESSAGE) from None


def call_backend(
    method: str,
    path: str,
    *,
    token: str | None = None,
    intake_token: str | None = None,
    json: Any = None,
    params: dict[str, Any] | None = None,
    audio: bytes | None = None,
    wait: Wait = Wait.NORMAL,
) -> Any:
    """Call the backend and return its JSON reply. Every failure raises ApiError with a user-facing message.

    audio is sent as the raw request body (a WAV recording), as the voice endpoint expects.
    """
    headers = credential_headers(token, intake_token)
    if audio is not None:
        headers["Content-Type"] = WAV_MEDIA_TYPE
    url = f"{get_settings().backend_url}{path}"
    try:
        response = send(method, url, headers, json, without_empty_values(params), audio, timeout_for(wait))
    except requests.ConnectTimeout:
        raise connection_error(method, "ConnectTimeout") from None
    except requests.Timeout:
        logger.warning("Backend call timed out: %s", method)
        raise ApiError(0, TIMED_OUT, TIMED_OUT_MESSAGE) from None
    except requests.RequestException as error:
        raise connection_error(method, type(error).__name__) from None
    return read_reply(response)


def connection_error(method: str, error_type: str) -> ApiError:
    """The error for a backend that could not be reached. Only the method and error type are logged."""
    logger.warning("Backend not reachable (%s): %s", error_type, method)
    return ApiError(0, CONNECTION_FAILED, CONNECTION_FAILED_MESSAGE)
