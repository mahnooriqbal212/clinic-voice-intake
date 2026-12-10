"""Staff sign-in for the app: one session per browser tab, kept only on the Streamlit server.

The token never reaches the browser: it lives in st.session_state. Before each call, a token that expires within
RENEW_BEFORE is swapped for a fresh one (POST /auth/refresh), so working staff stay signed in; after
JWT_EXPIRE_MINUTES without any activity the token simply expires and the next call signs the person out. A 401 at
any point ends the session with a calm notice; a 403 password_change_required shows the change-password screen.
Reloading the browser page starts a new tab session, so staff sign in again (the token is never stored in a cookie).
"""

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import Any

import streamlit as st

from ui.api import ApiError, call_backend
from ui.labels import Role

SESSION_KEY = "staff_session"
NOTICE_KEY = "staff_notice"
RENEW_BEFORE = timedelta(minutes=5)
PASSWORD_CHANGE_REQUIRED = "password_change_required"
SESSION_ENDED_MESSAGE = "Your session ended. Please sign in again."
SIGNED_OUT_MESSAGE = "You have signed out. Thank you."


@dataclass(frozen=True)
class StaffSession:
    token: str
    expires_at: datetime
    user: dict[str, Any]

    @property
    def role(self) -> str:
        return self.user["role"]


def session_from_reply(reply: dict[str, Any]) -> StaffSession:
    """A session from a TokenResponse (login, refresh and change-password all reply with one)."""
    return StaffSession(
        token=reply["access_token"],
        expires_at=datetime.fromisoformat(reply["expires_at"]),
        user=reply["user"],
    )


def current_session() -> StaffSession | None:
    return st.session_state.get(SESSION_KEY)


def current_user() -> dict[str, Any] | None:
    session = current_session()
    return session.user if session else None


def keep_session(session: StaffSession) -> None:
    st.session_state[SESSION_KEY] = session


def sign_in(email: str, password: str) -> StaffSession:
    """Sign in with email and password. Raises ApiError (for example 401 wrong details, 429 locked)."""
    reply = call_backend("POST", "/auth/login", json={"email": email.strip(), "password": password})
    session = session_from_reply(reply)
    keep_session(session)
    return session


def needs_renewal(session: StaffSession, now: datetime | None = None) -> bool:
    return session.expires_at - (now or datetime.now(UTC)) <= RENEW_BEFORE


def is_expired(session: StaffSession, now: datetime | None = None) -> bool:
    return session.expires_at <= (now or datetime.now(UTC))


def end_session(notice: str) -> None:
    """Forget everything this tab kept (token, kept replies, form values) and leave a notice for the sign-in page."""
    st.session_state.clear()
    st.session_state[NOTICE_KEY] = notice


def take_notice() -> str | None:
    """The notice left by the last sign-out, shown once."""
    return st.session_state.pop(NOTICE_KEY, None)


def leave_session(notice: str = SESSION_ENDED_MESSAGE) -> None:
    """End the session and show the sign-in page."""
    end_session(notice)
    st.rerun()


def renew_if_needed(session: StaffSession) -> StaffSession:
    """A fresh token when the current one expires soon. When renewing fails for a passing reason (for example
    the backend is busy), the current token is used while it is still valid."""
    if not needs_renewal(session):
        return session
    try:
        renewed = session_from_reply(call_backend("POST", "/auth/refresh", token=session.token))
    except ApiError as error:
        if error.status == HTTPStatus.UNAUTHORIZED or is_expired(session):
            leave_session()
        return session
    keep_session(renewed)
    return renewed


def require_password_change() -> None:
    """Mark the account as needing a new password; the app then shows the change-password screen."""
    session = current_session()
    if session:
        keep_session(replace(session, user={**session.user, "must_change_password": True}))
    st.rerun()


def staff_call(method: str, path: str, **options: Any) -> Any:
    """Call the backend as the signed-in staff member. Raises ApiError for problems the page should show.

    A missing or ended session, and an account that must change its password, switch screens instead of raising.
    """
    session = current_session()
    if session is None:
        leave_session()
    session = renew_if_needed(session)
    try:
        return call_backend(method, path, token=session.token, **options)
    except ApiError as error:
        if error.status == HTTPStatus.UNAUTHORIZED:
            leave_session()
        if error.code == PASSWORD_CHANGE_REQUIRED:
            require_password_change()
        raise


def change_password(current_password: str, new_password: str) -> None:
    """Choose a new password. The reply carries a fresh token (every earlier token stops working)."""
    reply = staff_call(
        "POST", "/auth/change-password", json={"current_password": current_password, "new_password": new_password}
    )
    keep_session(session_from_reply(reply))


def sign_out() -> None:
    """Stop the token at the backend (best effort) and forget the session. Used as a button callback."""
    session = current_session()
    if session:
        try:
            call_backend("POST", "/auth/logout", token=session.token)
        except ApiError:
            pass  # the token expires on its own soon; the tab forgets it now either way
    end_session(SIGNED_OUT_MESSAGE)


def signed_in_role() -> Role | None:
    session = current_session()
    if session is None:
        return None
    try:
        return Role(session.role)
    except ValueError:
        return None
