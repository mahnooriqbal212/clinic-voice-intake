"""The reception page: today's visits (with intake status and "needs attention"), patients, and booking.

Reception never sees anything medical: the backend sends identity details, visit times and intake status only.
A patient link is shown once, in a pop-up with a copy button; it is never kept by this page (the backend stores
only its fingerprint, so it cannot be shown again; a new link replaces the old one).
"""

from datetime import date, time
from typing import Any

import streamlit as st

from ui.api import ApiError
from ui.components import ATTENTION_HELP, empty_state, flash, page_header, show_error, show_visit_badges
from ui.dates import at_local, day_bounds, show_day, show_moment, show_time, today
from ui.labels import AppointmentStatus, IntakeStatus, Role
from ui.memory import forget, forget_prefix, remembered
from ui.session import staff_call
from ui.staff_page import open_staff_page

DAY = "reception:day"
DOCTOR_FILTER = "reception:doctor_filter"
DOCTORS = "reception:doctors"
VISITS_PREFIX = "reception:visits:"
PATIENTS_PREFIX = "reception:patients:"
PATIENT_SEARCH = "reception:patient_search"
PATIENT_OFFSET = "reception:patient_offset"
EDITING_PATIENT = "reception:editing_patient"
OPENED_PREFIX = "reception:opened:"
BOOK_PATIENT = "reception:book_patient"
BOOK_SEARCH = "reception:book_search"
BOOKED = "reception:booked"

PAGE_SIZE = 20
EARLIEST_BIRTH_DATE = date(1900, 1, 1)
MAX_NAME = 120
MAX_PHONE = 25
LINK_ALLOWED = frozenset({None, IntakeStatus.PENDING, IntakeStatus.IN_PROGRESS, IntakeStatus.EXPIRED})
LENGTH_CHOICES: list[int | None] = [None, 10, 15, 20, 30, 45, 60]
ALL_DOCTORS = None


# --- shared loading ---


def load_doctors() -> list[dict[str, Any]]:
    return staff_call("GET", "/reception/doctors")


def doctor_names() -> dict[str, str]:
    """Bookable doctors by id. An error here is shown by the caller."""
    return {doctor["id"]: doctor["full_name"] for doctor in remembered(DOCTORS, load_doctors)}


def refresh_visits() -> None:
    forget_prefix(VISITS_PREFIX)


def refresh_patients() -> None:
    forget_prefix(PATIENTS_PREFIX)


def load_patients(search: str | None, offset: int, limit: int = PAGE_SIZE) -> dict[str, Any]:
    return staff_call("GET", "/reception/patients", params={"search": search, "offset": offset, "limit": limit})


def patient_page(search: str | None, offset: int) -> dict[str, Any]:
    key = f"{PATIENTS_PREFIX}{search or ''}:{offset}"
    return remembered(key, lambda: load_patients(search, offset))


# --- intake links ---


def link_dialog(reply: dict[str, Any], patient_name: str) -> None:
    """Show the new link once. It is not kept anywhere after this pop-up closes."""
    st.write(f"Send this link to **{patient_name}** (for example by SMS or WhatsApp).")
    st.code(reply["link"], language=None, wrap_lines=True)
    st.caption(f"Use the copy button on the right of the link. It works until {show_moment(reply['expires_at'])}.")
    st.warning("This link is shown only once. If it is lost, make a new one: the old link then stops working.", icon=":material/visibility_off:")
    if st.button("Done", type="primary", width="stretch"):
        st.rerun()


def make_link(appointment_id: str, patient_name: str) -> None:
    try:
        with st.spinner("Making the link…"):
            reply = staff_call("POST", f"/reception/appointments/{appointment_id}/intake-link")
    except ApiError as error:
        show_error(error)
        return
    refresh_visits()
    st.dialog("Patient link", dismissible=False)(link_dialog)(reply, patient_name)


# --- visits ---


def load_visits(day: date, doctor_id: str | None) -> list[dict[str, Any]]:
    start, end = day_bounds(day)
    return staff_call("GET", "/reception/appointments", params={"start": start, "end": end, "doctor_id": doctor_id})


def move_visit(appointment_id: str, action: str, message: str) -> None:
    """Cancel or complete a visit."""
    try:
        staff_call("POST", f"/reception/appointments/{appointment_id}/{action}")
    except ApiError as error:
        show_error(error)
        return
    refresh_visits()
    flash(message)
    st.rerun()


def cancel_dialog(visit: dict[str, Any]) -> None:
    st.write(f"Cancel the visit of **{visit['patient_name']}** at {show_time(visit['scheduled_at'])} with {visit['doctor_name']}?")
    st.caption("The time becomes free for another booking. A cancelled visit cannot be opened again.")
    yes_column, no_column = st.columns(2)
    if yes_column.button("Yes, cancel the visit", type="primary", width="stretch"):
        move_visit(visit["id"], "cancel", "Visit cancelled.")
    if no_column.button("Keep it", width="stretch"):
        st.rerun()


def show_visit_actions(visit: dict[str, Any]) -> None:
    if visit["status"] != AppointmentStatus.SCHEDULED:
        return
    with st.popover("Actions", icon=":material/more_horiz:", width="stretch"):
        if visit["intake_status"] in LINK_ALLOWED:
            label = "Make patient link" if visit["intake_status"] is None else "Make a new link"
            if st.button(label, key=f"link-{visit['id']}", icon=":material/link:", width="stretch"):
                make_link(visit["id"], visit["patient_name"])
        if st.button("Mark as done", key=f"done-{visit['id']}", icon=":material/check:", width="stretch"):
            move_visit(visit["id"], "complete", "Visit marked as done.")
        if st.button("Cancel visit", key=f"cancel-{visit['id']}", icon=":material/event_busy:", width="stretch"):
            st.dialog("Cancel this visit?")(cancel_dialog)(visit)


def show_visit_row(visit: dict[str, Any]) -> None:
    with st.container(border=True):
        time_column, name_column, badge_column, action_column = st.columns([1, 3, 4, 1.4], vertical_alignment="center")
        time_column.markdown(f"**{show_time(visit['scheduled_at'])}**")
        name_column.markdown(f"**{visit['patient_name']}**  \n{visit['doctor_name']}")
        with badge_column:
            show_visit_badges(visit["intake_status"], visit["needs_attention"], visit["status"])
        with action_column:
            show_visit_actions(visit)


def show_visit_counts(visits: list[dict[str, Any]]) -> None:
    scheduled = [visit for visit in visits if visit["status"] == AppointmentStatus.SCHEDULED]
    without_link = sum(visit["intake_status"] is None for visit in scheduled)
    attention = sum(visit["needs_attention"] for visit in visits)
    visits_column, link_column, attention_column = st.columns(3)
    visits_column.metric("Visits", len(visits), border=True)
    link_column.metric("Still need a link", without_link, border=True)
    attention_column.metric("Need attention", attention, border=True, help=ATTENTION_HELP)


def show_visits_tab() -> None:
    try:
        doctors = doctor_names()
    except ApiError as error:
        show_error(error)
        return
    day_column, doctor_column, refresh_column = st.columns([2, 2, 1], vertical_alignment="bottom")
    day = day_column.date_input("Day", value=today(), key=DAY, format="DD/MM/YYYY")
    doctor_id = doctor_column.selectbox(
        "Doctor", [ALL_DOCTORS, *doctors], key=DOCTOR_FILTER,
        format_func=lambda choice: "All doctors" if choice is None else doctors.get(choice, "Doctor"),
    )
    refresh_column.button("Refresh", icon=":material/refresh:", on_click=refresh_visits, width="stretch")
    try:
        visits = remembered(f"{VISITS_PREFIX}{day.isoformat()}:{doctor_id}", lambda: load_visits(day, doctor_id))
    except ApiError as error:
        show_error(error)
        return
    if not visits:
        empty_state(f"No visits on {show_day(day)}. Use \"Book a visit\" to add one.", ":material/event_available:")
        return
    show_visit_counts(visits)
    for visit in visits:
        show_visit_row(visit)


# --- patients ---


def add_patient(full_name: str, phone: str, birth_date: date | None) -> None:
    if not full_name.strip() or not phone.strip() or birth_date is None:
        st.warning("Please fill in the name, phone and date of birth.")
        return
    body = {"full_name": full_name, "phone": phone, "date_of_birth": birth_date.isoformat()}
    try:
        patient = staff_call("POST", "/reception/patients", json=body)
    except ApiError as error:
        show_error(error)
        return
    refresh_patients()
    st.session_state[BOOK_PATIENT] = patient
    flash(f"{patient['full_name']} was added. You can book a visit for them now.")
    st.rerun()


def show_add_patient() -> None:
    with st.expander("Add a new patient", icon=":material/person_add:"):
        with st.form("add_patient", clear_on_submit=False):
            full_name = st.text_input("Full name", max_chars=MAX_NAME)
            phone = st.text_input("Phone", max_chars=MAX_PHONE, placeholder="0300 1234567")
            birth_date = st.date_input(
                "Date of birth", value=None, min_value=EARLIEST_BIRTH_DATE, max_value=today(), format="DD/MM/YYYY"
            )
            submitted = st.form_submit_button("Add patient", type="primary", icon=":material/person_add:")
        if submitted:
            add_patient(full_name, phone, birth_date)


def start_editing(patient_id: str) -> None:
    st.session_state[EDITING_PATIENT] = patient_id


def stop_editing() -> None:
    patient_id = st.session_state.pop(EDITING_PATIENT, None)
    if patient_id:
        forget(f"{OPENED_PREFIX}{patient_id}")


def choose_for_booking(patient: dict[str, Any]) -> None:
    st.session_state[BOOK_PATIENT] = patient
    flash(f"{patient['full_name']} is chosen. Open \"Book a visit\" to pick the doctor and time.")


def changed_details(patient: dict[str, Any], full_name: str, phone: str, birth_date: date | None) -> dict[str, str]:
    """Only the details that really changed (the backend refuses an empty change)."""
    new_values = {"full_name": full_name.strip(), "phone": phone.strip(), "date_of_birth": birth_date.isoformat() if birth_date else ""}
    return {field: value for field, value in new_values.items() if value and value != patient[field]}


def save_patient(patient: dict[str, Any], changes: dict[str, str]) -> None:
    if not changes:
        st.info("Nothing was changed.")
        return
    try:
        staff_call("PATCH", f"/reception/patients/{patient['id']}", json=changes)
    except ApiError as error:
        show_error(error)
        return
    refresh_patients()
    stop_editing()
    flash("Patient details saved.")
    st.rerun()


def show_edit_patient(patient_id: str) -> None:
    """Open one patient (written to the audit log) and correct their details."""
    try:
        patient = remembered(f"{OPENED_PREFIX}{patient_id}", lambda: staff_call("GET", f"/reception/patients/{patient_id}"))
    except ApiError as error:
        show_error(error)
        st.button("Back to the list", on_click=stop_editing)
        return
    with st.form(f"edit_patient_{patient_id}"):
        st.subheader(f"Correct details: {patient['full_name']}")
        full_name = st.text_input("Full name", patient["full_name"], max_chars=MAX_NAME)
        phone = st.text_input("Phone", patient["phone"], max_chars=MAX_PHONE)
        birth_date = st.date_input(
            "Date of birth", value=date.fromisoformat(patient["date_of_birth"]),
            min_value=EARLIEST_BIRTH_DATE, max_value=today(), format="DD/MM/YYYY",
        )
        save_column, cancel_column, _ = st.columns([1, 1, 3])
        save = save_column.form_submit_button("Save", type="primary", icon=":material/save:", width="stretch")
        cancel = cancel_column.form_submit_button("Cancel", width="stretch")
    if cancel:
        stop_editing()
        st.rerun()
    if save:
        save_patient(patient, changed_details(patient, full_name, phone, birth_date))


def show_patient_row(patient: dict[str, Any]) -> None:
    with st.container(border=True):
        name_column, detail_column, edit_column, book_column = st.columns([3, 3, 1.2, 1.4], vertical_alignment="center")
        name_column.markdown(f"**{patient['full_name']}**")
        born = date.fromisoformat(patient["date_of_birth"]).strftime("%d %b %Y")
        detail_column.caption(f"{patient['phone']} · born {born}")
        edit_column.button("Edit", key=f"edit-{patient['id']}", icon=":material/edit:", on_click=start_editing, args=(patient["id"],), width="stretch")
        book_column.button("Book visit", key=f"book-{patient['id']}", icon=":material/event:", on_click=choose_for_booking, args=(patient,), width="stretch")


def change_offset(offset: int) -> None:
    st.session_state[PATIENT_OFFSET] = max(offset, 0)


def show_patient_list() -> None:
    search = st.text_input(
        "Search by name", key=PATIENT_SEARCH, max_chars=MAX_NAME, icon=":material/search:",
        on_change=change_offset, args=(0,), placeholder="Type part of a name",
    ).strip() or None
    offset = st.session_state.get(PATIENT_OFFSET, 0)
    try:
        page = patient_page(search, offset)
    except ApiError as error:
        show_error(error)
        return
    if not page["items"]:
        empty_state("No patients found. Check the spelling, or add a new patient above.", ":material/person_search:")
        return
    for patient in page["items"]:
        show_patient_row(patient)
    back_column, next_column, _ = st.columns([1, 1, 3])
    if offset > 0:
        back_column.button("Previous", icon=":material/chevron_left:", on_click=change_offset, args=(offset - PAGE_SIZE,), width="stretch")
    if page["next_offset"] is not None:
        next_column.button("Next", icon=":material/chevron_right:", on_click=change_offset, args=(page["next_offset"],), width="stretch")


def show_patients_tab() -> None:
    show_add_patient()
    editing = st.session_state.get(EDITING_PATIENT)
    if editing:
        show_edit_patient(editing)
    else:
        show_patient_list()


# --- booking ---


def patient_label(patient: dict[str, Any]) -> str:
    born = date.fromisoformat(patient["date_of_birth"]).strftime("%d %b %Y")
    return f"{patient['full_name']} (born {born})"


def choose_booking_patient() -> dict[str, Any] | None:
    chosen = st.session_state.get(BOOK_PATIENT)
    if chosen:
        name_column, change_column = st.columns([4, 1], vertical_alignment="center")
        name_column.markdown(f"Patient: **{patient_label(chosen)}**")
        change_column.button("Choose another", on_click=lambda: st.session_state.pop(BOOK_PATIENT, None), width="stretch")
        return chosen
    search = st.text_input("Find the patient by name", key=BOOK_SEARCH, max_chars=MAX_NAME, icon=":material/search:").strip()
    if not search:
        st.caption("Type part of the patient's name. New patient? Add them in the Patients tab first.")
        return None
    try:
        matches = patient_page(search, 0)["items"]
    except ApiError as error:
        show_error(error)
        return None
    if not matches:
        empty_state("No patient with that name. Add them in the Patients tab first.", ":material/person_search:")
        return None
    by_id = {patient["id"]: patient for patient in matches}
    patient_id = st.selectbox("Patient", list(by_id), format_func=lambda choice: patient_label(by_id[choice]))
    return by_id[patient_id]


def book_visit(patient: dict[str, Any], doctor_id: str, day: date, clock: time, minutes: int | None, doctors: dict[str, str]) -> None:
    body = {
        "patient_id": patient["id"],
        "doctor_id": doctor_id,
        "scheduled_at": at_local(day, clock).isoformat(),
        "duration_minutes": minutes,
    }
    try:
        visit = staff_call("POST", "/reception/appointments", json=body)
    except ApiError as error:
        show_error(error)
        return
    refresh_visits()
    st.session_state.pop(BOOK_PATIENT, None)
    st.session_state[BOOKED] = {"id": visit["id"], "patient_name": visit["patient_name"]}
    flash(f"Visit booked: {visit['patient_name']} with {doctors.get(doctor_id, 'the doctor')}, {show_moment(visit['scheduled_at'])}.")
    st.rerun()


def show_just_booked() -> None:
    """After booking, offer the patient link straight away."""
    booked = st.session_state.get(BOOKED)
    if not booked:
        return
    with st.container(border=True):
        st.markdown(f"**{booked['patient_name']}** is booked. Make their intake link now?")
        link_column, later_column, _ = st.columns([1.3, 1, 2])
        if link_column.button("Make patient link", type="primary", icon=":material/link:", width="stretch"):
            st.session_state.pop(BOOKED, None)
            make_link(booked["id"], booked["patient_name"])
        later_column.button("Later", on_click=lambda: st.session_state.pop(BOOKED, None), width="stretch")


def show_booking_tab() -> None:
    show_just_booked()
    try:
        doctors = doctor_names()
    except ApiError as error:
        show_error(error)
        return
    if not doctors:
        empty_state("There are no doctors to book yet. The admin adds doctor accounts.", ":material/stethoscope:")
        return
    patient = choose_booking_patient()
    if patient is None:
        return
    with st.form("book_visit"):
        doctor_id = st.selectbox("Doctor", list(doctors), format_func=doctors.get)
        day_column, time_column, length_column = st.columns(3)
        day = day_column.date_input("Day", value=today(), min_value=today(), format="DD/MM/YYYY")
        clock = time_column.time_input("Time", value=time(9, 0), step=300)
        minutes = length_column.selectbox(
            "Length", LENGTH_CHOICES, format_func=lambda choice: "Clinic default" if choice is None else f"{choice} minutes"
        )
        submitted = st.form_submit_button("Book visit", type="primary", icon=":material/event_available:")
    if submitted:
        book_visit(patient, doctor_id, day, clock, minutes, doctors)


open_staff_page(Role.RECEPTIONIST, "Reception")
page_header("Reception", "Visits, patient links and bookings. Medical details are never shown here.")
visits_tab, patients_tab, booking_tab = st.tabs([":material/event_note: Visits", ":material/group: Patients", ":material/event_available: Book a visit"])
with visits_tab:
    show_visits_tab()
with patients_tab:
    show_patients_tab()
with booking_tab:
    show_booking_tab()
