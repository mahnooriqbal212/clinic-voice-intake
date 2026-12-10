"""Make sure the backend is awake before a page talks to it.

A hosted backend on a free plan goes to sleep after a quiet spell and needs up to a minute to wake. Normal calls
wait only a few seconds, so the first one after a sleep would fail. This module calls the backend's /health once
per browser tab, with a long wait and a calm "getting ready" message, and again whenever the tab has been quiet
long enough for the backend to have fallen asleep. When the backend is awake, /health answers in a fraction of a
second and nothing is shown (Streamlit shows a spinner only after half a second).
"""

from datetime import UTC, datetime, timedelta

import streamlit as st

from ui.api import ApiError, Wait, call_backend

HEALTH_PATH = "/health"
AWAKE_KEY = "backend_awake_at"
RECHECK_AFTER = timedelta(minutes=10)  # the host puts a backend to sleep after 15 quiet minutes
WAKING_MESSAGE = "Getting the clinic system ready. This can take up to a minute."
NOT_READY_MESSAGE = "The clinic system is not answering yet. Please wait a moment and try again."


def needs_wake_check(now: datetime) -> bool:
    """True when this tab has not reached the backend recently."""
    last_seen = st.session_state.get(AWAKE_KEY)
    return last_seen is None or now - last_seen >= RECHECK_AFTER


def wake_backend() -> bool:
    """Call /health with the long wait. True (and the time remembered) when the backend answered."""
    try:
        call_backend("GET", HEALTH_PATH, wait=Wait.WAKE)
    except ApiError:
        return False
    st.session_state[AWAKE_KEY] = datetime.now(UTC)
    return True


def ensure_backend_awake() -> None:
    """Wake the backend if needed; if it does not answer, show a calm message with a retry button and stop the page."""
    if not needs_wake_check(datetime.now(UTC)):
        return
    with st.spinner(WAKING_MESSAGE):
        awake = wake_backend()
    if awake:
        return
    st.warning(NOT_READY_MESSAGE, icon=":material/hourglass_top:")
    st.button("Try again", type="primary")  # any click reruns the page, which checks again
    st.stop()
