"""Helpers for page tests: start the app as a visitor, a staff member or a patient, and read what it shows."""

from datetime import UTC, datetime, timedelta
from typing import Any

from streamlit.testing.v1 import AppTest

from tests.conftest import HOME
from ui.session import SESSION_KEY, StaffSession
from ui.wake import AWAKE_KEY

PATIENT_PAGE = "pages/patient.py"
RUN_SECONDS = 20


def staff_user(role: str, must_change_password: bool = False) -> dict[str, Any]:
    return {
        "id": "11111111-1111-1111-1111-111111111111",
        "email": f"{role}@clinic.test",
        "full_name": f"Test {role.capitalize()}",
        "role": role,
        "must_change_password": must_change_password,
    }


def staff_session(role: str, must_change_password: bool = False, expires_in: timedelta = timedelta(minutes=30)) -> StaffSession:
    return StaffSession(
        token="staff-token",
        expires_at=datetime.now(UTC) + expires_in,
        user=staff_user(role, must_change_password),
    )


def token_reply(role: str, token: str = "staff-token", must_change_password: bool = False) -> dict[str, Any]:
    expires_at = (datetime.now(UTC) + timedelta(minutes=30)).isoformat()
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires_at,
        "user": staff_user(role, must_change_password),
    }


def awake_app() -> AppTest:
    """The whole app with the backend already marked awake, so page tests see only their own backend calls."""
    app = AppTest.from_file(HOME, default_timeout=RUN_SECONDS)
    app.session_state[AWAKE_KEY] = datetime.now(UTC)
    return app


def app_for(session: StaffSession | None = None, **state: Any) -> AppTest:
    """The whole app (Home.py decides the page), optionally signed in and with values already in the tab session."""
    app = awake_app()
    if session is not None:
        app.session_state[SESSION_KEY] = session
    for key, value in state.items():
        app.session_state[key] = value
    return app


def patient_app(token: str | None = "link-token") -> AppTest:
    app = awake_app()
    app.switch_page(PATIENT_PAGE)
    if token is not None:
        app.query_params["t"] = token
    return app


def page_text(app: AppTest) -> str:
    """Every visible text of the last run, joined (for "is this shown?" checks)."""
    parts: list[str] = []
    for kind in ("title", "header", "subheader", "markdown", "caption", "error", "warning", "info", "success", "text"):
        parts.extend(str(element.value) for element in getattr(app, kind))
    parts.extend(str(getattr(element.proto, "title", "")) for element in app.error)
    parts.extend(element.label for element in app.button)
    parts.extend(str(element.value) for element in app.metric)
    return "\n".join(parts)


def button(app: AppTest, label: str):
    """The button with this label (also form submit buttons)."""
    matches = [element for element in app.button if element.label == label]
    assert matches, f"no button {label!r}; buttons: {[element.label for element in app.button]}"
    return matches[0]


def no_exceptions(app: AppTest) -> None:
    assert not app.exception, [element.value for element in app.exception]
