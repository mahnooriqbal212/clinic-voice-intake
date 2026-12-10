"""The patient's link token: read once from the address, then kept only on the Streamlit server.

The link reception sends looks like /patient_intake?t=<token>. The page copies the token into st.session_state and
clears the address at once, so it no longer shows in the address bar. Every patient call sends it in the
X-Intake-Token header. Reloading the page starts a new tab session, so the patient opens their link again (it
works until it expires or the intake is finished).
"""

from typing import Any

import streamlit as st

from ui.api import call_backend
from ui.memory import forget_prefix

TOKEN_PARAMETER = "t"  # must match the backend's TOKEN_QUERY_PARAMETER
TOKEN_KEY = "patient_token"
PATIENT_PREFIX = "patient:"  # every kept patient value starts with this, so a new link starts clean


def capture_link_token() -> None:
    """Move a token from the address into the tab session, and clear the address."""
    if TOKEN_PARAMETER not in st.query_params:
        return
    token = st.query_params.get(TOKEN_PARAMETER, "")
    st.query_params.clear()
    if token != st.session_state.get(TOKEN_KEY):
        forget_prefix(PATIENT_PREFIX)  # a different link: nothing from the old one may show
        st.session_state[TOKEN_KEY] = token


def link_token() -> str | None:
    return st.session_state.get(TOKEN_KEY) or None


def forget_link() -> None:
    """Forget the token, for example once the intake is finished or withdrawn (the link stops working)."""
    st.session_state.pop(TOKEN_KEY, None)


def patient_call(method: str, path: str, **options: Any) -> Any:
    """Call a patient endpoint with this tab's link token. Raises ApiError."""
    return call_backend(method, path, intake_token=link_token(), **options)
