"""The doctor's page: my visits for a day, then one visit's summary to read, edit, confirm and approve.

Only the doctor's own visits come back from the backend. Opening a summary, the conversation or the comparison
with the AI's draft is written to the audit log, so each is fetched only when asked for and then kept for this tab.
Every edit and approval sends the revision the doctor read; a summary changed in another window is refused (409)
and the page offers to reload it. No screen here calls a language model.
"""

from datetime import date
from typing import Any

import streamlit as st

from ui.api import ApiError
from ui.components import (
    Badge,
    empty_state,
    flash,
    section_header,
    show_badge,
    show_error,
    show_text,
    show_visit_badges,
)
from ui.dates import age_on, day_bounds, show_day, show_moment, show_time, today
from ui.labels import (
    ANSWER_FIELDS,
    ANSWER_LABELS,
    END_REASON_LABELS,
    LANGUAGE_LABELS,
    LIST_ANSWER_FIELDS,
    MATCH_LABELS,
    MEDICINE_COLUMN_LABELS,
    MEDICINES_FIELD,
    OVERVIEW_FIELD,
    SEVERITY_FIELD,
    IntakeStatus,
    MatchKind,
    Role,
    SafetyResult,
    SummaryStatus,
    label_for,
)
from ui.memory import forget, forget_prefix, remember, remembered
from ui.session import staff_call
from ui.staff_page import open_staff_page
from ui.summaries import (
    MEDICINE_KEYS,
    close_matches,
    confirm_medicine_edit,
    describe_value,
    edit_from_form,
    field_value,
    medicine_rows,
    to_box_text,
    to_lines,
)

DAY = "doctor:day"
SELECTED = "doctor:selected"
EDITING = "doctor:editing"
LIST_PREFIX = "doctor:list:"
VISIT_PREFIX = "doctor:visit:"
SUMMARY_NOT_READY = "summary_not_ready"
CONVERSATION_NOT_FOUND = "conversation_not_found"
CHANGED = "conflict"
NO_MODEL_OVERVIEW = "structured-answers"
MAX_TEXT = 500
MAX_OVERVIEW = 2000
SEVERITY_CHOICES: list[int | None] = [None, *range(11)]

FLAG_BADGES: dict[str, Badge] = {
    "emergency_detected": Badge("Possible emergency flagged", "red", ":material/emergency:"),
    "safety_check_failed": Badge("A safety check could not run", "orange", ":material/warning:"),
    "asked_for_advice": Badge("Patient asked for advice", "violet", ":material/help:"),
}
CHECK_BADGES: dict[str, Badge] = {
    SafetyResult.SAFE: Badge("Check: no emergency", "green", ":material/verified_user:"),
    SafetyResult.EMERGENCY: Badge("Check: possible emergency", "red", ":material/emergency:"),
    SafetyResult.FAILED: Badge("Check could not run", "orange", ":material/warning:"),
}
SOURCE_LABELS: dict[str, str] = {"voice": ":material/mic: spoken", "typed": ":material/keyboard: typed"}


def visit_key(appointment_id: str, part: str) -> str:
    """Where one visit's kept replies live (summary, conversation, changes, and what is open)."""
    return f"{VISIT_PREFIX}{appointment_id}:{part}"


# --- my day ---


def load_day(day: date) -> list[dict[str, Any]]:
    start, end = day_bounds(day)
    return staff_call("GET", "/doctor/appointments", params={"start": start, "end": end})


def open_visit(appointment: dict[str, Any]) -> None:
    st.session_state[SELECTED] = appointment
    st.session_state[EDITING] = False


def refresh_day() -> None:
    forget_prefix(LIST_PREFIX)


def show_day_counts(visits: list[dict[str, Any]]) -> None:
    ready = sum(visit["intake_status"] == IntakeStatus.COMPLETED for visit in visits)
    attention = sum(visit["needs_attention"] for visit in visits)
    visits_column, ready_column, attention_column = st.columns(3)
    visits_column.metric("Visits", len(visits), border=True)
    ready_column.metric("Intakes ready to read", ready, border=True)
    attention_column.metric("Need attention", attention, border=True)


def show_visit_row(visit: dict[str, Any], day: date) -> None:
    with st.container(border=True):
        time_column, name_column, badge_column, button_column = st.columns([1, 3, 4, 1.4], vertical_alignment="center")
        time_column.markdown(f"**{show_time(visit['scheduled_at'])}**")
        name_column.markdown(f"**{visit['patient_name']}**  \nAge {age_on(visit['patient_date_of_birth'], day)}")
        with badge_column:
            show_visit_badges(visit["intake_status"], visit["needs_attention"], visit["status"])
        button_column.button(
            "Open", key=f"open-{visit['id']}", icon=":material/arrow_forward:", on_click=open_visit, args=(visit,), width="stretch"
        )


def show_my_day() -> None:
    section_header("My visits", "Open a visit to read the patient's intake summary.")
    day_column, refresh_column = st.columns([3, 1], vertical_alignment="bottom")
    day = day_column.date_input("Day", value=today(), key=DAY, format="DD/MM/YYYY")
    refresh_column.button("Refresh", icon=":material/refresh:", on_click=refresh_day, width="stretch")
    try:
        visits = remembered(f"{LIST_PREFIX}{day.isoformat()}", lambda: load_day(day))
    except ApiError as error:
        show_error(error)
        return
    if not visits:
        empty_state(f"You have no visits on {show_day(day)}.", ":material/event_available:")
        return
    show_day_counts(visits)
    for visit in visits:
        show_visit_row(visit, day)


# --- one visit: summary ---


def close_visit() -> None:
    st.session_state.pop(SELECTED, None)
    st.session_state[EDITING] = False
    refresh_day()  # statuses may have changed while the visit was open


def load_summary(appointment_id: str) -> dict[str, Any]:
    return staff_call("GET", f"/doctor/appointments/{appointment_id}/summary")


def keep_new_summary(appointment_id: str, summary: dict[str, Any]) -> None:
    """Keep the saved summary; the kept comparison is out of date now."""
    remember(visit_key(appointment_id, "summary"), summary)
    forget(visit_key(appointment_id, "changes"))
    st.session_state[EDITING] = False


def reload_summary(appointment_id: str) -> None:
    forget(visit_key(appointment_id, "summary"), visit_key(appointment_id, "changes"))
    st.session_state[EDITING] = False


def show_save_error(error: ApiError, appointment_id: str) -> None:
    """A refused save, with a reload button when the summary changed elsewhere or was approved meanwhile."""
    show_error(error)
    if error.code == CHANGED:
        st.button("Reload the summary", icon=":material/refresh:", on_click=reload_summary, args=(appointment_id,))


def save_edit(appointment_id: str, edit: dict[str, Any], message: str) -> None:
    try:
        with st.spinner("Saving…"):
            summary = staff_call("PUT", f"/doctor/appointments/{appointment_id}/summary", json=edit)
    except ApiError as error:
        show_save_error(error, appointment_id)
        return
    keep_new_summary(appointment_id, summary)
    flash(message)
    st.rerun()


def show_status_line(summary: dict[str, Any]) -> None:
    if summary["status"] == SummaryStatus.APPROVED:
        approved_by = summary.get("approved_by_name") or "a doctor"
        st.success(f"Approved by {approved_by} on {show_moment(summary['approved_at'])}. It can no longer be changed.", icon=":material/verified:")
    else:
        st.info("Draft written by the assistant. Please read it, correct anything needed, then approve it.", icon=":material/edit_note:")


def show_flags(summary: dict[str, Any]) -> None:
    flags = summary.get("flags") or {}
    raised = [badge for name, badge in FLAG_BADGES.items() if flags.get(name)]
    if raised:
        with st.container(horizontal=True):
            for badge in raised:
                show_badge(badge)


def show_overview(summary: dict[str, Any]) -> None:
    st.subheader("Overview")
    overview = summary.get(OVERVIEW_FIELD)
    if overview:
        show_text(overview)
    elif summary.get("ai_model") == NO_MODEL_OVERVIEW:
        st.caption("No overview was written for this intake. Please read the answers below.")
    else:
        st.caption("No overview.")


def show_answers(summary: dict[str, Any]) -> None:
    st.subheader("What the patient said")
    shown = [field for field in ANSWER_FIELDS if field != MEDICINES_FIELD and field_value(summary, field) is not None]
    if not shown:
        st.caption("No answers were recorded.")
    columns = st.columns(2)
    for position, field in enumerate(shown):
        with columns[position % 2]:
            st.markdown(f"**{ANSWER_LABELS[field]}**")
            show_text(describe_value(field, field_value(summary, field)))
    unanswered = summary.get("unanswered") or []
    if unanswered:
        st.caption("Not answered: " + ", ".join(label_for(ANSWER_LABELS, field) for field in unanswered))


def show_medicines(summary: dict[str, Any], appointment_id: str) -> None:
    st.subheader("Medicines")
    medicines = field_value(summary, MEDICINES_FIELD)
    if medicines is None:
        st.caption("Not given.")
        return
    if not medicines:
        st.caption("The patient said they take no medicines.")
        return
    rows = [{MEDICINE_COLUMN_LABELS[key]: row[key] for key in MEDICINE_KEYS} for row in medicine_rows(medicines)]
    for row in rows:
        row[MEDICINE_COLUMN_LABELS["match"]] = label_for(MATCH_LABELS, row[MEDICINE_COLUMN_LABELS["match"]])
    st.dataframe(rows, hide_index=True, width="stretch")
    if summary["status"] != SummaryStatus.DRAFT:
        return
    for index, medicine in close_matches(summary):
        label = f"Confirm: {medicine['as_said']} is {medicine.get('generic')}"
        if st.button(label, key=f"confirm-{appointment_id}-{index}", icon=":material/check:"):
            save_edit(appointment_id, confirm_medicine_edit(summary, index), "Medicine confirmed.")


def show_summary_facts(summary: dict[str, Any]) -> None:
    facts = [
        f"Ended: {label_for(END_REASON_LABELS, summary.get('end_reason'))}",
        f"Language: {label_for(LANGUAGE_LABELS, summary.get('language'))}",
        f"Draft written by: {summary.get('ai_model')}",
        f"Revision {summary['revision']}",
    ]
    st.caption(" · ".join(facts))


def approve_dialog(appointment_id: str, revision: int) -> None:
    st.write("After approval, this summary can never be changed again.")
    approve_column, cancel_column = st.columns(2)
    if approve_column.button("Approve", type="primary", icon=":material/verified:", width="stretch"):
        try:
            summary = staff_call(
                "POST", f"/doctor/appointments/{appointment_id}/summary/approve", json={"revision": revision}
            )
        except ApiError as error:
            show_save_error(error, appointment_id)
            return
        keep_new_summary(appointment_id, summary)
        refresh_day()
        flash("Summary approved.")
        st.rerun()
    if cancel_column.button("Cancel", width="stretch"):
        st.rerun()


def show_summary_actions(summary: dict[str, Any], appointment_id: str) -> None:
    if summary["status"] != SummaryStatus.DRAFT:
        return
    edit_column, approve_column, _ = st.columns([1, 1, 2])
    if edit_column.button("Edit summary", icon=":material/edit:", width="stretch"):
        st.session_state[EDITING] = True
        st.rerun()
    if approve_column.button("Approve", type="primary", icon=":material/verified:", width="stretch"):
        st.dialog("Approve this summary?")(approve_dialog)(appointment_id, summary["revision"])


def show_summary(summary: dict[str, Any], appointment_id: str) -> None:
    show_status_line(summary)
    show_flags(summary)
    show_overview(summary)
    show_answers(summary)
    show_medicines(summary, appointment_id)
    show_summary_facts(summary)
    show_summary_actions(summary, appointment_id)


# --- one visit: edit form ---


def answer_box(field: str, summary: dict[str, Any], form_key: str) -> Any:
    """The input for one answer field: a choice for severity, one item per line for lists, text otherwise."""
    value = field_value(summary, field)
    label = ANSWER_LABELS[field]
    key = f"{form_key}-{field}"
    if field == SEVERITY_FIELD:
        return st.selectbox(
            label, SEVERITY_CHOICES, index=SEVERITY_CHOICES.index(value), key=key,
            format_func=lambda choice: "Not given" if choice is None else str(choice),
        )
    if field in LIST_ANSWER_FIELDS:
        help_text = "One item per line. Leave empty for none." if isinstance(value, list) else "One item per line."
        return st.text_area(label, to_lines(value), key=key, help=help_text, height=100)
    return st.text_input(label, to_box_text(value), key=key, max_chars=MAX_TEXT)


def medicine_table(summary: dict[str, Any], form_key: str) -> list[dict[str, Any]]:
    edited = st.data_editor(
        medicine_rows(field_value(summary, MEDICINES_FIELD)) or [dict.fromkeys(MEDICINE_KEYS, "")],
        key=f"{form_key}-medicines",
        num_rows="dynamic",
        hide_index=True,
        width="stretch",
        column_order=MEDICINE_KEYS,
        column_config={
            "as_said": st.column_config.TextColumn(MEDICINE_COLUMN_LABELS["as_said"], max_chars=MAX_TEXT),
            "generic": st.column_config.TextColumn(MEDICINE_COLUMN_LABELS["generic"], max_chars=MAX_TEXT),
            "match": st.column_config.SelectboxColumn(
                MEDICINE_COLUMN_LABELS["match"],
                options=[kind.value for kind in MatchKind],
                format_func=lambda kind: label_for(MATCH_LABELS, kind),
                help="Choose \"Confirmed by doctor\" once you have checked the generic name.",
            ),
            "dose": st.column_config.TextColumn(MEDICINE_COLUMN_LABELS["dose"], max_chars=MAX_TEXT),
            "how_often": st.column_config.TextColumn(MEDICINE_COLUMN_LABELS["how_often"], max_chars=MAX_TEXT),
        },
    )
    return edited


def show_edit_form(summary: dict[str, Any], appointment_id: str) -> None:
    form_key = f"edit-{appointment_id}-{summary['revision']}"
    with st.form(form_key):
        st.subheader("Edit summary")
        st.caption("Your words are saved exactly as you type them. Leave a box empty when it was not said.")
        overview = st.text_area("Overview", to_box_text(summary.get(OVERVIEW_FIELD)), key=f"{form_key}-overview", max_chars=MAX_OVERVIEW, height=140)
        boxes: dict[str, Any] = {}
        columns = st.columns(2)
        fields = [field for field in ANSWER_FIELDS if field != MEDICINES_FIELD]
        for position, field in enumerate(fields):
            with columns[position % 2]:
                boxes[field] = answer_box(field, summary, form_key)
        st.markdown(f"**{ANSWER_LABELS[MEDICINES_FIELD]}**")
        st.caption("A medicine needs a generic name unless it is marked \"Not recognised\". Empty rows are ignored.")
        rows = medicine_table(summary, form_key)
        save_column, cancel_column, _ = st.columns([1, 1, 3])
        save = save_column.form_submit_button("Save changes", type="primary", icon=":material/save:", width="stretch")
        cancel = cancel_column.form_submit_button("Cancel", width="stretch")
    if cancel:
        st.session_state[EDITING] = False
        st.rerun()
    if save:
        save_edit(appointment_id, edit_from_form(summary, overview, boxes, rows), "Summary saved.")


# --- one visit: conversation and changes ---


def load_conversation(appointment_id: str) -> dict[str, Any]:
    return staff_call("GET", f"/doctor/appointments/{appointment_id}/conversation")


def load_changes(appointment_id: str) -> dict[str, Any]:
    return staff_call("GET", f"/doctor/appointments/{appointment_id}/summary/changes")


def show_doctor_message(message: dict[str, Any]) -> None:
    is_patient = message["role"] == "patient"
    with st.chat_message("user" if is_patient else "assistant", avatar=":material/person:" if is_patient else ":material/medical_services:"):
        show_text(message["text"])
        details = [show_time(message["at"])]
        if is_patient:
            details.append(SOURCE_LABELS.get(message.get("source") or "typed", ""))
        st.caption(" · ".join(details))
        if is_patient and message.get("check"):
            show_badge(CHECK_BADGES.get(message["check"], Badge(message["check"], "gray", ":material/help:")))


def show_conversation(appointment_id: str) -> None:
    try:
        conversation = remembered(visit_key(appointment_id, "conversation"), lambda: load_conversation(appointment_id))
    except ApiError as error:
        if error.code == CONVERSATION_NOT_FOUND:
            empty_state(error.message, ":material/forum:")
        else:
            show_error(error)
        return
    st.caption(f"Language: {label_for(LANGUAGE_LABELS, conversation.get('language'))}")
    for message in conversation["messages"]:
        show_doctor_message(message)


def show_changes(appointment_id: str) -> None:
    try:
        changes = remembered(visit_key(appointment_id, "changes"), lambda: load_changes(appointment_id))
    except ApiError as error:
        show_error(error)
        return
    changed = changes.get("changed_fields") or []
    if not changed:
        empty_state("You have not changed anything from the assistant's draft.", ":material/compare_arrows:")
        return
    st.caption(f"{len(changed)} part(s) differ from the draft written by {changes.get('ai_model')}.")
    for field in changed:
        st.markdown(f"**{label_for(ANSWER_LABELS, field)}**")
        draft_column, now_column = st.columns(2)
        with draft_column.container(border=True):
            st.caption("Assistant's draft")
            show_text(describe_value(field, field_value(changes["ai_draft"], field)))
        with now_column.container(border=True):
            st.caption("Now")
            show_text(describe_value(field, field_value(changes["current"], field)))


def show_on_request(appointment_id: str, part: str, label: str, icon: str, show: Any) -> None:
    """A button that opens one more record (audited by the backend) only when the doctor asks."""
    open_key = visit_key(appointment_id, f"open-{part}")
    if not st.session_state.get(open_key):
        if st.button(label, key=f"show-{part}-{appointment_id}", icon=icon):
            st.session_state[open_key] = True
            st.rerun()
        return
    with st.expander(label, expanded=True, icon=icon):
        show(appointment_id)


# --- one visit ---


def show_visit_header(visit: dict[str, Any]) -> None:
    st.button("Back to my visits", icon=":material/arrow_back:", on_click=close_visit)
    section_header(
        visit["patient_name"],
        f"Age {age_on(visit['patient_date_of_birth'], today())} · Visit {show_moment(visit['scheduled_at'])}",
    )
    with st.container(horizontal=True):
        show_visit_badges(visit["intake_status"], visit["needs_attention"], visit["status"])


def show_visit(visit: dict[str, Any]) -> None:
    appointment_id = visit["id"]
    show_visit_header(visit)
    try:
        summary = remembered(visit_key(appointment_id, "summary"), lambda: load_summary(appointment_id))
    except ApiError as error:
        summary = None
        if error.code == SUMMARY_NOT_READY:
            empty_state(error.message, ":material/hourglass_top:")
        else:
            show_error(error)
            st.button("Try again", icon=":material/refresh:", on_click=reload_summary, args=(appointment_id,))
    if summary is not None:
        if st.session_state.get(EDITING) and summary["status"] == SummaryStatus.DRAFT:
            show_edit_form(summary, appointment_id)
        else:
            show_summary(summary, appointment_id)
    st.divider()
    show_on_request(appointment_id, "conversation", "Show conversation", ":material/forum:", show_conversation)
    if summary is not None:
        show_on_request(appointment_id, "changes", "What I changed", ":material/compare_arrows:", show_changes)


open_staff_page(Role.DOCTOR, "Doctor dashboard")
selected = st.session_state.get(SELECTED)
if selected:
    show_visit(selected)
else:
    show_my_day()
