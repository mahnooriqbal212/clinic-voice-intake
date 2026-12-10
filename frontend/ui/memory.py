"""Backend replies kept for one browser tab, so a rerun does not call the backend again.

Streamlit runs the whole page script again on every click. Without this, opening a summary would be fetched (and
written to the audit log) once per click. Replies live in st.session_state, which belongs to one browser tab on
the Streamlit server: never st.cache_data, whose cache is shared by every visitor.
"""

from collections.abc import Callable
from typing import Any

import streamlit as st


def remembered[T](key: str, load: Callable[[], T]) -> T:
    """The value kept under key, loading it once. A failed load keeps nothing, so the next run tries again."""
    if key not in st.session_state:
        st.session_state[key] = load()
    return st.session_state[key]


def remember(key: str, value: Any) -> None:
    """Keep a fresh value (for example the reply of a save)."""
    st.session_state[key] = value


def forget(*keys: str) -> None:
    """Drop kept values, so the next run loads them again."""
    for key in keys:
        st.session_state.pop(key, None)


def forget_prefix(prefix: str) -> None:
    """Drop every kept value whose key starts with prefix."""
    for key in [key for key in st.session_state if isinstance(key, str) and key.startswith(prefix)]:
        del st.session_state[key]
