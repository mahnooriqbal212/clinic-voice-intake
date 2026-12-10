"""The clinic's front page: how patients start, and the one sign-in form for all staff."""

import streamlit as st

from ui.api import ApiError
from ui.components import card, demo_footer, page_header, show_error
from ui.session import sign_in, take_notice

PATIENT_STEPS = (
    "Open the link the clinic sent you by SMS or WhatsApp.",
    "Choose your language and read the short consent.",
    "Answer a few questions by typing or speaking.",
)


def show_patient_card() -> None:
    with card("patients"):
        st.subheader(":material/forum: Patients")
        st.write("Tell us how you feel before your visit. Your doctor reads and checks everything.")
        st.markdown("**How it works**")
        st.markdown("\n".join(f"{number}. {step}" for number, step in enumerate(PATIENT_STEPS, start=1)))
        st.caption("No account or password needed. English, Urdu or Roman Urdu.")


def show_sign_in_form() -> None:
    with card("staff"):
        st.subheader(":material/badge: Staff")
        # The form fills the card; the stretching space pushes the button and its note to the bottom edge.
        with st.form("sign_in", border=False, height="stretch"):
            email = st.text_input("Email", autocomplete="username", max_chars=254)
            password = st.text_input("Password", type="password", autocomplete="current-password", max_chars=128)
            st.space("small")
            st.space("stretch")
            submitted = st.form_submit_button("Sign in", type="primary", icon=":material/login:", width="stretch")
            st.caption("Accounts are made by the clinic admin. Ask them if you cannot sign in.")
        if submitted:
            try_sign_in(email, password)


def try_sign_in(email: str, password: str) -> None:
    if not email.strip() or not password:
        st.warning("Please enter your email and password.")
        return
    try:
        with st.spinner("Signing in…"):
            sign_in(email, password)
    except ApiError as error:
        show_error(error)
        return
    st.rerun()


def show_welcome() -> None:
    page_header("Clinic Voice Intake", "A calm way to prepare for your visit.")
    notice = take_notice()
    if notice:
        st.success(notice, icon=":material/check_circle:")
    patient_column, staff_column = st.columns(2, gap="large")
    with patient_column:
        show_patient_card()
    with staff_column:
        show_sign_in_form()
    demo_footer()


show_welcome()
