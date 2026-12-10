"""The admin page: doctor and receptionist accounts, and the audit log. Admin never sees medical details.

A temporary password is shown once, in a pop-up with a copy button, and is never kept by this page. The audit log
is read newest first, a page at a time ("Older" goes further back by the last entry's number).
"""

from datetime import date
from typing import Any

import streamlit as st

from ui.api import ApiError
from ui.components import Badge, card, empty_state, flash, show_badge, show_error
from ui.dates import day_bounds, show_moment, today
from ui.errors import wait_text
from ui.labels import (
    ACTOR_LABELS,
    AUDIT_ACTION_LABELS,
    ROLE_LABELS,
    TARGET_LABELS,
    Role,
    label_for,
)
from ui.memory import forget, forget_prefix, remembered
from ui.session import staff_call
from ui.staff_page import open_staff_page
from ui.theme import AUDIT_TABLE_KEY, PAGER_KEY, TAB_ACTION_KEY

STAFF = "admin:staff"
AUDIT_PREFIX = "admin:audit:"
AUDIT_FILTERS = "admin:audit_filters"
AUDIT_PAGES = "admin:audit_pages"  # the before_id of each page opened so far ("Newer" goes back through them)
PASSWORD_TO_SHOW = "admin:password_to_show"  # (name, password, reason) for one run only
NEW_ACCOUNT = "new"
RESET_ACCOUNT = "reset"
MAX_NAME = 120
MAX_EMAIL = 254
AUDIT_PAGE_SIZE = 50
AUDIT_TABLE_HEIGHT = 520  # pixels; the table scrolls inside this height
SHORT_ID_LENGTH = 8
MANAGEABLE_ROLES = (Role.DOCTOR, Role.RECEPTIONIST)
STAFF_COLUMNS = {Role.DOCTOR: "Doctors", Role.RECEPTIONIST: "Receptionists"}  # one column per role

ACTIVE_BADGE = Badge("Active", "green", ":material/check_circle:")
DISABLED_BADGE = Badge("Disabled", "gray", ":material/block:")
FIRST_SIGN_IN_BADGE = Badge("Waiting for first sign-in", "blue", ":material/key:")


# --- staff accounts ---


def load_staff() -> list[dict[str, Any]]:
    return staff_call("GET", "/admin/staff")


def refresh_staff() -> None:
    forget(STAFF)


def password_dialog(full_name: str, temporary_password: str, intro: str) -> None:
    """Show a temporary password once. It is not kept anywhere after this pop-up closes."""
    st.write(intro)
    st.code(temporary_password, language=None)
    st.caption(f"Give it to {full_name} in person or by a private message. At first sign-in they choose their own password.")
    st.warning("This password is shown only once. If it is lost, reset the password again.", icon=":material/visibility_off:")
    if st.button("Done", type="primary", width="stretch"):
        st.rerun()


def show_password(full_name: str, temporary_password: str, intro: str) -> None:
    st.dialog("Temporary password", dismissible=False)(password_dialog)(full_name, temporary_password, intro)


def create_account(full_name: str, email: str, role: Role) -> None:
    """Create the account from the pop-up, close it, and show the temporary password in its own pop-up on the
    next run (a pop-up cannot open inside another one)."""
    if not full_name.strip() or not email.strip():
        st.warning("Please fill in the name and email.")
        return
    try:
        reply = staff_call("POST", "/admin/staff", json={"full_name": full_name, "email": email, "role": role})
    except ApiError as error:
        show_error(error)
        return
    refresh_staff()
    account = reply["account"]
    st.session_state[PASSWORD_TO_SHOW] = (account["full_name"], reply["temporary_password"], NEW_ACCOUNT)
    st.rerun()


def add_account_dialog() -> None:
    with st.form("add_staff", border=False):
        full_name = st.text_input("Full name", max_chars=MAX_NAME)
        email = st.text_input("Email (used to sign in)", max_chars=MAX_EMAIL, type="email")
        role = st.segmented_control(
            "Role", MANAGEABLE_ROLES, default=Role.DOCTOR, required=True, format_func=lambda choice: ROLE_LABELS[choice]
        )
        submitted = st.form_submit_button("Create account", type="primary", icon=":material/person_add:", width="stretch")
    if submitted:
        create_account(full_name, email, role)


def add_account_button() -> None:
    """The header button that opens the "Add a staff member" pop-up."""
    if st.button("Add a staff member", icon=":material/person_add:", key="add-staff"):
        st.dialog("Add a staff member")(add_account_dialog)()


def refresh_everything() -> None:
    forget(STAFF)
    forget_prefix(AUDIT_PREFIX)


def show_refresh_button() -> None:
    """One Refresh, at the right end of the tab row, for both tabs."""
    with st.container(key=TAB_ACTION_KEY, horizontal=True):
        st.button("Refresh", icon=":material/refresh:", type="tertiary", on_click=refresh_everything, key="refresh-admin")


def account_action(account_id: str, action: str, message: str) -> None:
    """Disable, enable or unlock an account."""
    try:
        staff_call("POST", f"/admin/staff/{account_id}/{action}")
    except ApiError as error:
        show_error(error)
        return
    refresh_staff()
    flash(message)
    st.rerun()


def reset_password(account: dict[str, Any]) -> None:
    """Reset from the confirmation pop-up, close it, and show the password in its own pop-up on the next run
    (a pop-up cannot open inside another one). The password waits in the tab session for that one run only."""
    try:
        reply = staff_call("POST", f"/admin/staff/{account['id']}/reset-password")
    except ApiError as error:
        show_error(error)
        return
    refresh_staff()
    st.session_state[PASSWORD_TO_SHOW] = (account["full_name"], reply["temporary_password"], RESET_ACCOUNT)
    st.rerun()


def show_waiting_password() -> None:
    """Open the pop-up for a password made by a new account or a reset, and forget it at once."""
    waiting = st.session_state.pop(PASSWORD_TO_SHOW, None)
    if waiting:
        full_name, temporary_password, reason = waiting
        if reason == NEW_ACCOUNT:
            intro = f"The account for **{full_name}** is ready."
        else:
            intro = f"**{full_name}** has a new temporary password. Their current sign-ins have ended."
        show_password(full_name, temporary_password, intro)


def confirm_dialog(account: dict[str, Any], kind: str) -> None:
    """Ask before disabling an account or resetting its password."""
    name = account["full_name"]
    if kind == "disable":
        st.write(f"Disable **{name}**? They are signed out at once and cannot sign in until you enable the account again.")
        label = "Yes, disable"
    else:
        st.write(f"Give **{name}** a new temporary password? Their current sign-ins end at once.")
        label = "Yes, reset"
    yes_column, no_column = st.columns(2)
    if yes_column.button(label, type="primary", width="stretch", key=f"confirm-{kind}"):
        if kind == "disable":
            account_action(account["id"], "disable", f"{name} was disabled.")
        else:
            reset_password(account)
    if no_column.button("Cancel", width="stretch", key=f"cancel-{kind}"):
        st.rerun()


def show_account_actions(item: dict[str, Any]) -> None:
    account = item["account"]
    account_id = account["id"]
    with st.popover("Actions", icon=":material/more_horiz:", width="stretch"):
        if account["is_active"]:
            if st.button("Disable account", key=f"disable-{account_id}", icon=":material/block:", width="stretch"):
                st.dialog("Disable this account?")(confirm_dialog)(account, "disable")
        elif st.button("Enable account", key=f"enable-{account_id}", icon=":material/check_circle:", width="stretch"):
            account_action(account_id, "enable", f"{account['full_name']} can sign in again.")
        if st.button("Reset password", key=f"reset-{account_id}", icon=":material/key:", width="stretch"):
            st.dialog("Reset the password?")(confirm_dialog)(account, "reset")
        if item["locked_seconds"] > 0 and st.button("Unlock sign-in", key=f"unlock-{account_id}", icon=":material/lock_open:", width="stretch"):
            account_action(account_id, "unlock", f"{account['full_name']} can try to sign in again now.")


def show_account_row(item: dict[str, Any]) -> None:
    """One account card: the name with its status tags right after it, the email under it, and the actions."""
    account = item["account"]
    with card(f"staff-{account['id']}", stretch=False):
        details_column, action_column = st.columns([4, 1.3], vertical_alignment="center")
        with details_column:
            with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                st.markdown(f"**{account['full_name']}**", width="content")
                show_badge(ACTIVE_BADGE if account["is_active"] else DISABLED_BADGE)
                if account["must_change_password"]:
                    show_badge(FIRST_SIGN_IN_BADGE)
                if item["locked_seconds"] > 0:
                    show_badge(Badge(f"Sign-in locked for {wait_text(item['locked_seconds'])}", "orange", ":material/lock:"))
            st.caption(account["email"])
        with action_column:
            show_account_actions(item)


def show_role_column(role: Role, heading: str, accounts: list[dict[str, Any]]) -> None:
    """All accounts of one role, one card under another, under a heading with how many there are."""
    st.subheader(f"{heading} ({len(accounts)})")
    if not accounts:
        empty_state(f"No {heading.lower()} yet. Use \"Add a staff member\" at the top.", ":material/group_add:")
    for item in accounts:
        show_account_row(item)


def show_staff_tab() -> None:
    try:
        accounts = remembered(STAFF, load_staff)
    except ApiError as error:
        show_error(error)
        return
    columns = st.columns(len(STAFF_COLUMNS), gap="large")
    for column, (role, heading) in zip(columns, STAFF_COLUMNS.items(), strict=True):
        with column:
            show_role_column(role, heading, [item for item in accounts if item["account"]["role"] == role])


# --- audit log ---


def staff_choices(admin: dict[str, Any]) -> dict[str, str]:
    """People to filter the log by: me, then every doctor and receptionist."""
    choices = {admin["id"]: f"{admin['full_name']} (me)"}
    try:
        for item in remembered(STAFF, load_staff):
            choices[item["account"]["id"]] = item["account"]["full_name"]
    except ApiError:
        pass  # the person filter is optional; the staff tab shows the error
    return choices


def apply_filters(filters: dict[str, Any]) -> None:
    st.session_state[AUDIT_FILTERS] = filters
    st.session_state[AUDIT_PAGES] = []
    forget_prefix(AUDIT_PREFIX)


def show_audit_filters(admin: dict[str, Any]) -> None:
    people = staff_choices(admin)
    with card("audit-filters", stretch=False), st.form("audit_filters", border=False):
        action_column, person_column, target_column = st.columns(3)
        action = action_column.selectbox(
            "What happened", [None, *AUDIT_ACTION_LABELS], format_func=lambda choice: "Anything" if choice is None else AUDIT_ACTION_LABELS[choice]
        )
        user_id = person_column.selectbox(
            "Who", [None, *people], format_func=lambda choice: "Anyone" if choice is None else people[choice]
        )
        target_type = target_column.selectbox(
            "About", [None, *TARGET_LABELS], format_func=lambda choice: "Anything" if choice is None else TARGET_LABELS[choice]
        )
        from_column, to_column, button_column = st.columns([2, 2, 1], vertical_alignment="bottom")
        since = from_column.date_input("From", value=None, max_value=today(), format="DD/MM/YYYY")
        until = to_column.date_input("To (including this day)", value=None, max_value=today(), format="DD/MM/YYYY")
        with button_column:
            submitted = st.form_submit_button("Show entries", icon=":material/filter_list:", width="stretch")
    if submitted:
        if since and until and since > until:
            st.warning("\"From\" must be on or before \"To\".")
            return
        apply_filters({"action": action, "user_id": user_id, "target_type": target_type, "since": since, "until": until})
        st.rerun()


def audit_params(filters: dict[str, Any], before_id: int | None) -> dict[str, Any]:
    since: date | None = filters.get("since")
    until: date | None = filters.get("until")
    return {
        "action": filters.get("action"),
        "user_id": filters.get("user_id"),
        "target_type": filters.get("target_type"),
        "since": day_bounds(since)[0] if since else None,
        "until": day_bounds(until)[1] if until else None,
        "before_id": before_id,
        "limit": AUDIT_PAGE_SIZE,
    }


def load_audit_page(filters: dict[str, Any], before_id: int | None) -> dict[str, Any]:
    return staff_call("GET", "/admin/audit-log", params=audit_params(filters, before_id))


def who(entry: dict[str, Any]) -> str:
    if entry.get("user_full_name"):
        return f"{entry['user_full_name']} ({entry.get('user_email')})"
    return label_for(ACTOR_LABELS, entry["actor_role"])


def audit_rows(entries: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {
            "When": show_moment(entry["created_at"]),
            "What happened": label_for(AUDIT_ACTION_LABELS, entry["action"]),
            "Who": who(entry),
            "As": label_for(ACTOR_LABELS, entry["actor_role"]),
            "About": label_for(TARGET_LABELS, entry.get("target_type")) if entry.get("target_type") else "",
            "Record": (entry.get("target_id") or "")[:SHORT_ID_LENGTH],
        }
        for entry in entries
    ]


def go_older(before_id: int) -> None:
    st.session_state.setdefault(AUDIT_PAGES, []).append(before_id)


def go_newer() -> None:
    pages = st.session_state.get(AUDIT_PAGES, [])
    if pages:
        pages.pop()


def show_audit_tab(admin: dict[str, Any]) -> None:
    show_audit_filters(admin)
    filters = st.session_state.get(AUDIT_FILTERS, {})
    pages = st.session_state.setdefault(AUDIT_PAGES, [])
    before_id = pages[-1] if pages else None
    try:
        page = remembered(f"{AUDIT_PREFIX}{before_id}", lambda: load_audit_page(filters, before_id))
    except ApiError as error:
        show_error(error)
        return
    if not page["items"]:
        empty_state("No entries match these filters.", ":material/manage_search:")
    else:
        with st.container(key=AUDIT_TABLE_KEY):
            st.table(audit_rows(page["items"]), hide_index=True, height=AUDIT_TABLE_HEIGHT)
    with st.container(key=PAGER_KEY, horizontal=True, horizontal_alignment="distribute"):
        st.button("Newer", icon=":material/chevron_left:", type="tertiary", on_click=go_newer, disabled=not pages)
        st.button(
            "Older", icon=":material/chevron_right:", icon_position="right", type="tertiary", on_click=go_older,
            args=(page["next_before_id"],), disabled=page["next_before_id"] is None,
        )


admin_user = open_staff_page(Role.ADMIN, "Admin", extra_action=add_account_button)
show_waiting_password()
show_refresh_button()
staff_tab, audit_tab = st.tabs([":material/group: Staff accounts", ":material/history: Audit log"])
with staff_tab:
    show_staff_tab()
with audit_tab:
    show_audit_tab(admin_user)
