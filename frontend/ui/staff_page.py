"""The opening lines every staff page shares: wide layout, role check, page header and kept messages."""

from collections.abc import Callable
from typing import Any

import streamlit as st

from ui.components import show_flash, staff_header
from ui.labels import Role
from ui.session import current_user, sign_out


def open_staff_page(role: Role, title: str, extra_action: Callable[[], None] | None = None) -> dict[str, Any]:
    """Start a staff page and return the signed-in user. The app only lists a page for its own role, and the
    backend refuses every other role anyway; this check just keeps a stray visit calm."""
    st.set_page_config(page_title=title, layout="wide")
    user = current_user()
    if user is None or user.get("role") != role:
        st.info("Please sign in to see this page.", icon=":material/lock:")
        st.stop()
    staff_header(user, title, sign_out, extra_action)
    show_flash()
    return user
