"""The clinic app's entry point: it decides which pages this browser tab may show.

Streamlit only shows or hides pages; every access rule is enforced by the backend. The patient page is always
reachable at /patient_intake (the address in the link reception sends), but it is never listed in a menu. Signed-in
staff see their own role's page, or the change-password screen while their password is temporary.

Every page's URL path differs from its file name on purpose. Streamlit also has an older mode that turns each file
in a folder called pages/ into a page of its own; a URL path equal to a file name could start that file directly,
skipping this entry point and its page choice.
"""

from typing import NamedTuple

import streamlit as st

from ui.labels import Role
from ui.session import current_user
from ui.theme import apply_theme
from ui.wake import ensure_backend_awake

PATIENT_PAGE_PATH = "patient_intake"  # must match the backend's PATIENT_PAGE_PATH ("/patient_intake")


class StaffPage(NamedTuple):
    path: str
    title: str
    icon: str
    url_path: str


ROLE_PAGES: dict[Role, StaffPage] = {
    Role.DOCTOR: StaffPage("pages/doctor_dashboard.py", "Doctor dashboard", ":material/stethoscope:", "doctor"),
    Role.RECEPTIONIST: StaffPage("pages/reception.py", "Reception", ":material/event_note:", "front-desk"),
    Role.ADMIN: StaffPage("pages/admin.py", "Admin", ":material/admin_panel_settings:", "staff-admin"),
}


def patient_page() -> st.Page:
    return st.Page(
        "pages/patient.py",
        title="Before your visit",
        icon=":material/forum:",
        url_path=PATIENT_PAGE_PATH,
        visibility="hidden",
    )


def welcome_page() -> st.Page:
    return st.Page(
        "pages/welcome.py", title="Clinic Voice Intake", icon=":material/local_hospital:", url_path="start", default=True
    )


def change_password_page() -> st.Page:
    return st.Page(
        "pages/change_password.py", title="Choose a new password", icon=":material/key:", url_path="new-password", default=True
    )


def role_page(role: Role) -> st.Page:
    page = ROLE_PAGES[role]
    return st.Page(page.path, title=page.title, icon=page.icon, url_path=page.url_path, default=True)


def main_page(user: dict | None) -> st.Page:
    """The page this tab opens on: sign-in, password change, or the staff member's own page."""
    if user is None:
        return welcome_page()
    if user.get("must_change_password"):
        return change_password_page()
    try:
        return role_page(Role(user["role"]))
    except (KeyError, ValueError):
        return welcome_page()


def build_pages() -> list[st.Page]:
    return [main_page(current_user()), patient_page()]


st.set_page_config(page_title="Clinic Voice Intake", page_icon=":material/local_hospital:", layout="centered")
apply_theme()
ensure_backend_awake()
st.navigation(build_pages(), position="hidden").run()
