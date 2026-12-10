"""Small page pieces shared by every page: headers, badges, empty states, errors and right-to-left text."""

import html
import re
from collections.abc import Callable
from typing import NamedTuple

import streamlit as st

from ui.api import ApiError
from ui.errors import friendly_message
from ui.labels import ROLE_LABELS, AppointmentStatus, IntakeStatus, label_for
from ui.theme import RTL_CLASS

URDU_SCRIPT = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")


class Badge(NamedTuple):
    label: str
    color: str
    icon: str


NO_LINK_BADGE = Badge("No link yet", "gray", ":material/link_off:")
INTAKE_BADGES: dict[str, Badge] = {
    IntakeStatus.PENDING: Badge("Link sent", "blue", ":material/send:"),
    IntakeStatus.IN_PROGRESS: Badge("Answering", "violet", ":material/forum:"),
    IntakeStatus.COMPLETED: Badge("Ready for doctor", "green", ":material/task_alt:"),
    IntakeStatus.EXPIRED: Badge("Link expired", "gray", ":material/schedule:"),
    IntakeStatus.WITHDRAWN: Badge("Withdrawn", "gray", ":material/block:"),
}
APPOINTMENT_BADGES: dict[str, Badge] = {
    AppointmentStatus.SCHEDULED: Badge("Scheduled", "blue", ":material/event:"),
    AppointmentStatus.COMPLETED: Badge("Done", "green", ":material/check:"),
    AppointmentStatus.CANCELLED: Badge("Cancelled", "gray", ":material/event_busy:"),
}
ATTENTION_BADGE = Badge("Needs attention", "red", ":material/emergency:")
ATTENTION_HELP = "An answer may describe an emergency. Please check on this patient."


def has_urdu_script(text: str) -> bool:
    return bool(URDU_SCRIPT.search(text))


def show_badge(badge: Badge, help_text: str | None = None) -> None:
    st.badge(badge.label, icon=badge.icon, color=badge.color, help=help_text)


def intake_badge(status: str | None) -> Badge:
    """The badge for an intake status; no intake yet means no link was made."""
    if status is None:
        return NO_LINK_BADGE
    return INTAKE_BADGES.get(status, Badge(label_for({}, status), "gray", ":material/help:"))


def appointment_badge(status: str) -> Badge:
    return APPOINTMENT_BADGES.get(status, Badge(label_for({}, status), "gray", ":material/help:"))


def show_visit_badges(intake_status: str | None, needs_attention: bool, visit_status: str | None = None) -> None:
    """The badges of one visit row: attention first (it matters most), then visit and intake status."""
    if needs_attention:
        show_badge(ATTENTION_BADGE, ATTENTION_HELP)
    if visit_status and visit_status != AppointmentStatus.SCHEDULED:
        show_badge(appointment_badge(visit_status))
    show_badge(intake_badge(intake_status))


def page_header(title: str, subtitle: str | None = None) -> None:
    st.title(title)
    if subtitle:
        st.caption(subtitle)


def show_text(text: str, right_to_left: bool | None = None) -> None:
    """Show plain text safely (never as HTML), right to left when it is Urdu script.

    right_to_left None means: decide from the text itself.
    """
    if right_to_left is None:
        right_to_left = has_urdu_script(text)
    if not right_to_left:
        st.markdown(html.escape(text).replace("\n", "  \n"))
        return
    safe = html.escape(text).replace("\n", "<br>")
    st.markdown(f'<div class="{RTL_CLASS}" dir="rtl">{safe}</div>', unsafe_allow_html=True)


def card(name: str, stretch: bool = True):
    """A bordered card with its own surface colour. With stretch, cards side by side in columns all grow to the
    height of the tallest one; on a phone, where columns stack, each card is as tall as its content. Cards in a
    list (one under another) use stretch=False, so each is as tall as its content."""
    return st.container(border=True, height="stretch" if stretch else "content", key=f"clinic-card-{name}")


def empty_state(message: str, icon: str = ":material/inbox:") -> None:
    """A calm message where a list or a record would be."""
    st.info(message, icon=icon)


def show_error(error: ApiError) -> None:
    st.error(friendly_message(error), icon=":material/error:")


def staff_header(
    user: dict, title: str, on_sign_out: Callable[[], None], extra_action: Callable[[], None] | None = None
) -> None:
    """The top of every staff page: the page title with who is signed in under it, and on the right an optional
    page action (for example "Add a staff member") next to the Sign out button."""
    title_column, action_column = st.columns([3, 2], vertical_alignment="center")
    with title_column:
        st.title(title)
        st.caption(f"Signed in as **{user['full_name']}** · {label_for(ROLE_LABELS, user['role'])}")
    with action_column, st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center"):
        if extra_action is not None:
            extra_action()
        st.button("Sign out", icon=":material/logout:", on_click=on_sign_out)


def section_header(title: str, subtitle: str | None = None) -> None:
    """A heading inside a page, one level below the page title."""
    st.subheader(title)
    if subtitle:
        st.caption(subtitle)


FLASH_KEY = "flash_message"


def flash(message: str) -> None:
    """Keep a short success message for the next run (a rerun clears the page, so it is shown after it)."""
    st.session_state[FLASH_KEY] = message


def show_flash() -> None:
    """Show the kept success message once, as a small toast."""
    message = st.session_state.pop(FLASH_KEY, None)
    if message:
        st.toast(message, icon=":material/check_circle:")


def demo_footer() -> None:
    st.divider()
    st.caption("Demo project. Synthetic (fake) patient data only. The assistant never diagnoses or gives medical advice.")
