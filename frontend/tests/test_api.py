"""The backend client: credentials, waiting times, error reading and failed connections."""

from http.cookiejar import Cookie

import pytest
import requests

from tests.conftest import FakeResponse, error_body
from ui import api
from ui.api import ApiError, Wait, build_http_session, call_backend, read_reply


def test_staff_call_sends_bearer_token_only(backend):
    backend.on("GET", "/auth/me", {"id": "1"})
    call_backend("GET", "/auth/me", token="staff-token")
    headers = backend.calls[0].headers
    assert headers == {"Authorization": "Bearer staff-token"}


def test_patient_call_sends_intake_header_only(backend):
    backend.on("GET", "/patient/session", {"status": "pending"})
    call_backend("GET", "/patient/session", intake_token="link-token")
    assert backend.calls[0].headers == {"X-Intake-Token": "link-token"}


def test_audio_is_sent_as_raw_wav_body(backend):
    backend.on("POST", "/patient/voice/transcribe", {"text": "hello"})
    call_backend("POST", "/patient/voice/transcribe", intake_token="t", audio=b"RIFF....WAVE")
    call = backend.calls[0]
    assert call.data == b"RIFF....WAVE"
    assert call.headers["Content-Type"] == "audio/wav"


def test_empty_query_parameters_are_left_out(backend):
    backend.on("GET", "/reception/patients", {"items": [], "next_offset": None})
    call_backend("GET", "/reception/patients", token="t", params={"search": None, "offset": 0})
    assert backend.calls[0].params == {"offset": 0}


def test_no_content_reply_is_none():
    assert read_reply(FakeResponse(204)) is None


def test_error_reply_keeps_code_message_and_retry_after():
    response = FakeResponse(429, error_body("too_many_requests", "Too many attempts."), {"Retry-After": "42"})
    with pytest.raises(ApiError) as caught:
        read_reply(response)
    error = caught.value
    assert (error.status, error.code, error.message, error.retry_after) == (429, "too_many_requests", "Too many attempts.", 42)


def test_validation_reply_keeps_field_problems():
    body = error_body("validation_error", "Some fields are missing or invalid.", fields=[{"field": "body.phone", "problem": "bad"}])
    with pytest.raises(ApiError) as caught:
        read_reply(FakeResponse(422, body))
    assert caught.value.fields == (api.FieldProblem("body.phone", "bad"),)


def test_reply_without_error_shape_gets_a_calm_message():
    with pytest.raises(ApiError) as caught:
        read_reply(FakeResponse(502, raw=b"<html>Bad gateway</html>"))
    assert caught.value.code == api.UNREADABLE_REPLY
    assert "<html>" not in caught.value.message


def test_error_text_stays_out_of_the_exception_text():
    response = FakeResponse(400, error_body("bad_request", "Some private words"))
    with pytest.raises(ApiError) as caught:
        read_reply(response)
    assert str(caught.value) == "bad_request"


@pytest.mark.parametrize(
    ("raised", "code"),
    [
        (requests.ConnectionError("refused"), api.CONNECTION_FAILED),
        (requests.ConnectTimeout("slow connect"), api.CONNECTION_FAILED),
        (requests.ReadTimeout("slow reply"), api.TIMED_OUT),
    ],
)
def test_failed_connection_becomes_api_error(backend, raised, code):
    backend.raise_on("GET", "/health", raised)
    with pytest.raises(ApiError) as caught:
        call_backend("GET", "/health")
    assert (caught.value.status, caught.value.code) == (0, code)
    assert caught.value.__cause__ is None  # raised "from None": no library text travels along


def test_waiting_times_come_from_settings():
    assert api.timeout_for(Wait.NORMAL)[1] < api.timeout_for(Wait.VOICE)[1] < api.timeout_for(Wait.TURN)[1]


def test_shared_session_retries_only_failed_connections():
    retry = build_http_session().get_adapter("https://backend.test").max_retries
    assert (retry.connect, retry.read, retry.status, retry.redirect) == (1, 0, 0, 0)


def test_shared_session_accepts_no_cookies():
    session = build_http_session()
    cookie = Cookie(0, "s", "v", None, False, "backend.test", True, False, "/", True, False, None, False, None, None, {})
    request = requests.Request("GET", "https://backend.test/").prepare()
    assert not session.cookies._policy.set_ok(cookie, requests.cookies.MockRequest(request))
