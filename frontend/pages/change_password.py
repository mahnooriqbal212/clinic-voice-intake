"""The screen staff see while their password is temporary: they choose their own before anything else."""

import streamlit as st

from ui.api import ApiError
from ui.components import flash, page_header, show_error, staff_header
from ui.session import change_password, current_user, sign_out

MIN_PASSWORD_LENGTH = 12  # the backend's MIN_PASSWORD_LENGTH; the backend checks it again
MAX_PASSWORD_LENGTH = 128


def password_problem(current: str, new: str, repeated: str) -> str | None:
    """A problem the person can fix before anything is sent, or None."""
    if not current or not new:
        return "Please fill in every field."
    if len(new) < MIN_PASSWORD_LENGTH:
        return f"Your new password needs at least {MIN_PASSWORD_LENGTH} characters."
    if new != repeated:
        return "The two new passwords are not the same."
    if new == current:
        return "Please choose a password different from the current one."
    return None


def show_form() -> None:
    with st.form("change_password"):
        current = st.text_input("Current password (the one you were given)", type="password", max_chars=MAX_PASSWORD_LENGTH)
        new = st.text_input(
            "New password",
            type="password",
            max_chars=MAX_PASSWORD_LENGTH,
            help=f"At least {MIN_PASSWORD_LENGTH} characters. A short sentence is easy to remember and hard to guess.",
        )
        repeated = st.text_input("New password again", type="password", max_chars=MAX_PASSWORD_LENGTH)
        submitted = st.form_submit_button("Save my new password", type="primary", icon=":material/key:")
    if submitted:
        save_password(current, new, repeated)


def save_password(current: str, new: str, repeated: str) -> None:
    problem = password_problem(current, new, repeated)
    if problem:
        st.warning(problem)
        return
    try:
        with st.spinner("Saving…"):
            change_password(current, new)
    except ApiError as error:
        show_error(error)
        return
    flash("Your new password is saved.")
    st.rerun()


PAGE_TITLE = "Choose your own password"

user = current_user()
if user:
    staff_header(user, PAGE_TITLE, sign_out)
else:
    page_header(PAGE_TITLE)
st.write("For your safety, please replace the temporary password you were given.")
show_form()
