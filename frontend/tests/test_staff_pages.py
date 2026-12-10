"""Staff sign-in, renewal and the doctor, reception and admin pages, with the backend faked."""

from datetime import timedelta

from tests.page_helpers import app_for, button, no_exceptions, page_text, staff_session, token_reply
from ui.session import SESSION_KEY

VISIT = {
    "id": "22222222-2222-2222-2222-222222222222",
    "scheduled_at": "2026-12-10T05:00:00+00:00",
    "ends_at": "2026-12-10T05:15:00+00:00",
    "status": "scheduled",
    "patient_id": "33333333-3333-3333-3333-333333333333",
    "patient_name": "Ayesha Siddiqui",
    "intake_status": "completed",
    "needs_attention": True,
    "patient_date_of_birth": "1990-05-14",
}
SUMMARY_PATH = f"/doctor/appointments/{VISIT['id']}/summary"
SUMMARY = {
    "overview": "Two days of headache.",
    "answers": {
        "chief_complaint": "headache",
        "severity": 6,
        "allergies": [],
        "medicines": [{"as_said": "Panadol CF", "generic": "paracetamol", "match": "close", "dose": None, "how_often": None}],
    },
    "unanswered": ["onset"],
    "flags": {"emergency_detected": True, "safety_check_failed": False, "asked_for_advice": False},
    "end_reason": "plan_complete",
    "language": "ur-roman",
    "status": "draft",
    "revision": 3,
    "ai_model": "openai:gpt-5.4-mini",
    "approved_at": None,
    "approved_by_name": None,
}


# --- sign-in and sessions ---


def test_visitor_sees_patient_help_and_staff_sign_in(backend):
    app = app_for().run()
    no_exceptions(app)
    text = page_text(app)
    assert "Open the link the clinic sent you" in text
    assert "Sign in" in text
    assert backend.calls == []  # the front page calls nothing


def test_sign_in_opens_the_role_page(backend):
    backend.on("POST", "/auth/login", token_reply("doctor"))
    backend.on("GET", "/doctor/appointments", [])
    app = app_for().run()
    app.text_input[0].input("doctor@clinic.test")
    app.text_input[1].input("a long password")
    button(app, "Sign in").click().run()
    no_exceptions(app)
    assert backend.calls_to("POST", "/auth/login")[0].json == {"email": "doctor@clinic.test", "password": "a long password"}
    assert "My visits" in page_text(app)
    assert "You have no visits" in page_text(app)


def test_wrong_password_shows_the_backend_message(backend):
    backend.fail("POST", "/auth/login", 401, "unauthorized", "Email or password is incorrect.")
    app = app_for().run()
    app.text_input[0].input("doctor@clinic.test")
    app.text_input[1].input("wrong")
    button(app, "Sign in").click().run()
    assert "Email or password is incorrect." in page_text(app)
    assert SESSION_KEY not in app.session_state


def test_temporary_password_shows_the_change_screen(backend):
    app = app_for(staff_session("receptionist", must_change_password=True)).run()
    no_exceptions(app)
    assert "Choose your own password" in page_text(app)
    assert backend.calls == []


def test_password_change_is_checked_before_sending(backend):
    app = app_for(staff_session("receptionist", must_change_password=True)).run()
    app.text_input[0].input("temporary-pass")
    app.text_input[1].input("short")
    app.text_input[2].input("short")
    button(app, "Save my new password").click().run()
    assert "at least 12 characters" in page_text(app)
    assert backend.calls == []


def test_password_change_stores_the_fresh_token(backend):
    backend.on("POST", "/auth/change-password", token_reply("receptionist", token="new-token"))
    backend.on("GET", "/reception/doctors", [])
    app = app_for(staff_session("receptionist", must_change_password=True)).run()
    for position, value in enumerate(["temporary-pass", "my new long password", "my new long password"]):
        app.text_input[position].input(value)
    button(app, "Save my new password").click().run()
    no_exceptions(app)
    assert app.session_state[SESSION_KEY].token == "new-token"
    assert "Reception" in page_text(app)


def test_ended_session_returns_to_sign_in_with_a_notice(backend):
    backend.fail("GET", "/doctor/appointments", 401, "unauthorized", "Please log in again.")
    app = app_for(staff_session("doctor")).run()
    no_exceptions(app)
    assert "Your session ended. Please sign in again." in page_text(app)
    assert SESSION_KEY not in app.session_state


def test_token_is_renewed_shortly_before_it_expires(backend):
    backend.on("POST", "/auth/refresh", token_reply("doctor", token="renewed-token"))
    backend.on("GET", "/doctor/appointments", [])
    app = app_for(staff_session("doctor", expires_in=timedelta(minutes=2))).run()
    no_exceptions(app)
    assert backend.calls[0].path == "/auth/refresh"
    assert backend.calls_to("GET", "/doctor/appointments")[0].headers == {"Authorization": "Bearer renewed-token"}


def test_sign_out_stops_the_token_and_forgets_the_session(backend):
    backend.on("GET", "/doctor/appointments", [])
    backend.on("POST", "/auth/logout", status=204)
    app = app_for(staff_session("doctor")).run()
    button(app, "Sign out").click().run()
    assert backend.calls_to("POST", "/auth/logout")
    assert SESSION_KEY not in app.session_state
    assert "You have signed out" in page_text(app)


# --- doctor ---


def test_doctor_day_shows_visits_with_attention_badge(backend):
    backend.on("GET", "/doctor/appointments", [VISIT])
    app = app_for(staff_session("doctor")).run()
    no_exceptions(app)
    text = page_text(app)
    assert "Ayesha Siddiqui" in text
    assert "Needs attention" in text
    assert "Ready for doctor" in text
    params = backend.calls_to("GET", "/doctor/appointments")[0].params
    assert set(params) == {"start", "end"}


def test_doctor_summary_shows_flags_and_is_fetched_once(backend):
    backend.on("GET", SUMMARY_PATH, SUMMARY)
    app = app_for(staff_session("doctor"), **{"doctor:selected": VISIT}).run()
    no_exceptions(app)
    text = page_text(app)
    assert "Possible emergency flagged" in text
    assert "Two days of headache." in text
    assert "Not answered: When it started" in text
    app.run()  # a rerun (any click) must not open the summary again: each open is audited
    assert len(backend.calls_to("GET", SUMMARY_PATH)) == 1
    assert not backend.calls_to("GET", f"/doctor/appointments/{VISIT['id']}/conversation")  # only on request


def test_doctor_confirms_a_close_medicine_with_the_revision(backend):
    confirmed = {**SUMMARY, "revision": 4, "answers": {**SUMMARY["answers"], "medicines": [{**SUMMARY["answers"]["medicines"][0], "match": "confirmed"}]}}
    backend.on("GET", SUMMARY_PATH, SUMMARY)
    backend.on("PUT", SUMMARY_PATH, confirmed)
    app = app_for(staff_session("doctor"), **{"doctor:selected": VISIT}).run()
    button(app, "Confirm: Panadol CF is paracetamol").click().run()
    no_exceptions(app)
    body = backend.calls_to("PUT", SUMMARY_PATH)[0].json
    assert body["revision"] == 3
    assert body["answers"]["medicines"][0]["match"] == "confirmed"
    assert "Confirm: Panadol CF is paracetamol" not in page_text(app)


def test_summary_changed_elsewhere_offers_a_reload(backend):
    backend.on("GET", SUMMARY_PATH, SUMMARY)
    backend.fail("PUT", SUMMARY_PATH, 409, "conflict", "This summary was changed in another window. Please reload it and try again.")
    app = app_for(staff_session("doctor"), **{"doctor:selected": VISIT}).run()
    button(app, "Confirm: Panadol CF is paracetamol").click().run()
    text = page_text(app)
    assert "changed in another window" in text
    assert "Reload the summary" in text


def test_unfinished_intake_shows_a_calm_empty_state(backend):
    backend.fail("GET", SUMMARY_PATH, 404, "summary_not_ready", "The patient has not finished the intake yet.")
    app = app_for(staff_session("doctor"), **{"doctor:selected": VISIT}).run()
    no_exceptions(app)
    assert "The patient has not finished the intake yet." in page_text(app)
    assert "Show conversation" in page_text(app)


# --- reception and admin ---


def test_reception_day_shows_status_and_attention_only(backend):
    reception_visit = {key: value for key, value in VISIT.items() if key != "patient_date_of_birth"}
    reception_visit.update({"doctor_id": "44444444-4444-4444-4444-444444444444", "doctor_name": "Dr Bilal Ahmed"})
    backend.on("GET", "/reception/doctors", [{"id": reception_visit["doctor_id"], "full_name": "Dr Bilal Ahmed"}])
    backend.on("GET", "/reception/appointments", [reception_visit])
    backend.on("GET", "/reception/patients", {"items": [], "next_offset": None})
    app = app_for(staff_session("receptionist")).run()
    no_exceptions(app)
    text = page_text(app)
    assert "Ayesha Siddiqui" in text and "Dr Bilal Ahmed" in text
    assert "Needs attention" in text
    assert not any(call.path.startswith(("/doctor", "/admin", "/patient")) for call in backend.calls)


def test_admin_staff_list_shows_status_and_lock(backend):
    account = {
        "id": "55555555-5555-5555-5555-555555555555",
        "email": "rec@clinic.test",
        "full_name": "Sara Malik",
        "role": "receptionist",
        "must_change_password": True,
        "is_active": True,
        "created_at": "2026-12-01T09:00:00+00:00",
    }
    backend.on("GET", "/admin/staff", [{"account": account, "locked_seconds": 300}])
    backend.on("GET", "/admin/audit-log", {"items": [], "next_before_id": None})
    app = app_for(staff_session("admin")).run()
    no_exceptions(app)
    text = page_text(app)
    assert "Sara Malik" in text
    assert "Waiting for first sign-in" in text
    assert "Sign-in locked for about 5 minutes" in text
    assert backend.calls_to("GET", "/admin/audit-log")[0].params == {"limit": 50}


def kept_anywhere(app, secret: str) -> bool:
    """Whether any value kept in the tab session contains the secret (the repr lists every key and value)."""
    return secret in repr(app.session_state)


def test_reception_link_is_shown_once_and_never_kept(backend):
    visit = {key: value for key, value in VISIT.items() if key != "patient_date_of_birth"}
    visit.update({"intake_status": None, "needs_attention": False, "doctor_id": "44444444-4444-4444-4444-444444444444", "doctor_name": "Dr Bilal Ahmed"})
    link = "http://localhost:8501/patient_intake?t=secret-token"
    backend.on("GET", "/reception/doctors", [{"id": visit["doctor_id"], "full_name": "Dr Bilal Ahmed"}])
    backend.on("GET", "/reception/appointments", [visit])
    backend.on("GET", "/reception/patients", {"items": [], "next_offset": None})
    backend.on("POST", f"/reception/appointments/{visit['id']}/intake-link", {"link": link, "expires_at": "2026-12-11T05:00:00+00:00", "intake_status": "pending"})
    app = app_for(staff_session("receptionist")).run()
    button(app, "Make patient link").click().run()
    no_exceptions(app)
    assert [element.value for element in app.code] == [link]
    assert not kept_anywhere(app, "secret-token")
    button(app, "Done").click().run()
    assert link not in [element.value for element in app.code]


def test_admin_reset_shows_the_temporary_password_once(backend):
    account = {
        "id": "55555555-5555-5555-5555-555555555555", "email": "doc@clinic.test", "full_name": "Dr Bilal Ahmed",
        "role": "doctor", "must_change_password": False, "is_active": True, "created_at": "2026-12-01T09:00:00+00:00",
    }
    backend.on("GET", "/admin/staff", [{"account": account, "locked_seconds": 0}])
    backend.on("GET", "/admin/audit-log", {"items": [], "next_before_id": None})
    backend.on("POST", f"/admin/staff/{account['id']}/reset-password", {"temporary_password": "Temp-Pass-1234"})
    app = app_for(staff_session("admin")).run()
    button(app, "Reset password").click().run()
    button(app, "Yes, reset").click().run()
    no_exceptions(app)
    assert len(backend.calls_to("POST", f"/admin/staff/{account['id']}/reset-password")) == 1
    assert [element.value for element in app.code] == ["Temp-Pass-1234"]
    assert not kept_anywhere(app, "Temp-Pass-1234")


def test_admin_header_shows_who_is_signed_in_and_one_refresh(backend):
    backend.on("GET", "/admin/staff", [])
    backend.on("GET", "/admin/audit-log", {"items": [], "next_before_id": None})
    app = app_for(staff_session("admin")).run()
    no_exceptions(app)
    assert app.title[0].value == "Admin"
    assert "Signed in as **Test Admin**" in app.caption[0].value
    assert "Staff accounts and the audit log." not in page_text(app)
    assert [item.label for item in app.button if item.label == "Refresh"] == ["Refresh"]


def test_admin_adds_a_staff_member_from_the_header_pop_up(backend):
    account = {
        "id": "66666666-6666-6666-6666-666666666666", "email": "desk@clinic.test", "full_name": "Hina Raza",
        "role": "receptionist", "must_change_password": True, "is_active": True, "created_at": "2026-12-01T09:00:00+00:00",
    }
    backend.on("GET", "/admin/staff", [])
    backend.on("GET", "/admin/audit-log", {"items": [], "next_before_id": None})
    backend.on("POST", "/admin/staff", {"account": account, "temporary_password": "Temp-Pass-5678"})
    app = app_for(staff_session("admin")).run()
    button(app, "Add a staff member").click().run()
    app.text_input[0].set_value("Hina Raza")
    app.text_input[1].set_value("desk@clinic.test")
    button(app, "Create account").click().run()
    no_exceptions(app)
    assert backend.calls_to("POST", "/admin/staff")[0].json["full_name"] == "Hina Raza"
    assert [element.value for element in app.code] == ["Temp-Pass-5678"]
    assert not kept_anywhere(app, "Temp-Pass-5678")


def test_admin_lists_doctors_and_receptionists_in_their_own_columns(backend):
    doctor = {
        "id": "77777777-7777-7777-7777-777777777777", "email": "doc@clinic.test", "full_name": "Dr Bilal Ahmed",
        "role": "doctor", "must_change_password": True, "is_active": True, "created_at": "2026-12-01T09:00:00+00:00",
    }
    backend.on("GET", "/admin/staff", [{"account": doctor, "locked_seconds": 0}])
    backend.on("GET", "/admin/audit-log", {"items": [], "next_before_id": None})
    app = app_for(staff_session("admin")).run()
    no_exceptions(app)
    headings = [element.value for element in app.subheader]
    assert "Doctors (1)" in headings and "Receptionists (0)" in headings
    text = page_text(app)
    assert "No receptionists yet." in text
    assert "Waiting for first sign-in" in text


def test_audit_log_pages_with_text_buttons_and_no_extra_note(backend):
    entry = {
        "id": 120, "action": "login_succeeded", "actor_role": "admin", "user_id": None, "user_full_name": None,
        "user_email": None, "target_type": None, "target_id": None, "created_at": "2026-12-10T09:00:00+00:00",
    }
    backend.on("GET", "/admin/staff", [])
    backend.on("GET", "/admin/audit-log", {"items": [entry], "next_before_id": 120})
    app = app_for(staff_session("admin")).run()
    newer, older = button(app, "Newer"), button(app, "Older")
    assert newer.disabled and not older.disabled
    assert "The log only grows" not in page_text(app)
    older.click().run()
    no_exceptions(app)
    assert backend.calls_to("GET", "/admin/audit-log")[-1].params["before_id"] == 120
    assert not button(app, "Newer").disabled
