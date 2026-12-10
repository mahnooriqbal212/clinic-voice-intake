"""The patient page: link handling, consent, sending answers, the help box and ended links."""

from tests.page_helpers import button, no_exceptions, page_text, patient_app
from ui.labels import Language
from ui.patient_link import TOKEN_KEY
from ui.patient_texts import Text, text

CONSENT_TEXT = "Before your visit, this assistant will ask you some questions."
SESSION = {
    "status": "pending",
    "consent_needed": True,
    "language": None,
    "link_expires_at": "2026-12-11T05:00:00+00:00",
    "visit_starts_at": "2026-12-10T05:00:00+00:00",
    "doctor_name": "Dr Bilal Ahmed",
    "consent_version": "v1",
    "consent_texts": {"en": CONSENT_TEXT, "ur": "یہ اسسٹنٹ آپ سے کچھ سوال پوچھے گا۔", "ur-roman": "Yeh assistant aap se kuch sawal poochay ga."},
}
STARTED = {**SESSION, "status": "in_progress", "consent_needed": False, "language": "en"}
GREETING = {"role": "assistant", "text": "Hello. What brings you in today?", "at": "2026-12-10T04:00:00+00:00"}
CONVERSATION = {"status": "in_progress", "messages": [GREETING]}


def reply(texts: list[str], finished: bool = False, emergency: bool = False) -> dict:
    return {
        "status": "completed" if finished else "in_progress",
        "replies": [{"role": "assistant", "text": item, "at": "2026-12-10T04:01:00+00:00"} for item in texts],
        "finished": finished,
        "show_emergency_help": emergency,
    }


def started_app(backend):
    backend.on("GET", "/patient/session", STARTED)
    backend.on("GET", "/patient/conversation", CONVERSATION)
    return patient_app().run()


def test_link_token_leaves_the_address_and_travels_in_its_header(backend):
    backend.on("GET", "/patient/session", SESSION)
    app = patient_app("link-123").run()
    no_exceptions(app)
    assert "t" not in app.query_params
    assert app.session_state[TOKEN_KEY] == "link-123"
    assert backend.calls[0].headers == {"X-Intake-Token": "link-123"}
    assert CONSENT_TEXT in page_text(app)
    assert "Dr Bilal Ahmed" in page_text(app)


def test_consent_sends_version_and_language_then_shows_the_greeting(backend):
    backend.on("GET", "/patient/session", SESSION)
    backend.on("POST", "/patient/consent", STARTED)
    backend.on("GET", "/patient/conversation", CONVERSATION)
    app = patient_app().run()
    button(app, text(Language.ENGLISH, Text.AGREE)).click().run()
    no_exceptions(app)
    assert backend.calls_to("POST", "/patient/consent")[0].json == {"consent_version": "v1", "language": "en"}
    assert "What brings you in today?" in page_text(app)


def test_urdu_consent_is_shown_right_to_left(backend):
    backend.on("GET", "/patient/session", SESSION)
    app = patient_app().run()
    app.segmented_control[0].set_value(Language.URDU).run()
    no_exceptions(app)
    assert any('dir="rtl"' in element.value and "اسسٹنٹ" in element.value for element in app.markdown)


def test_answer_is_sent_once_and_the_reply_is_shown(backend):
    backend.on("POST", "/patient/messages", reply(["Since when do you have it?"]))
    app = started_app(backend)
    app.chat_input[0].set_value("I have a headache").run()
    no_exceptions(app)
    calls = backend.calls_to("POST", "/patient/messages")
    assert [call.json for call in calls] == [{"text": "I have a headache", "source": "typed"}]
    assert "Since when do you have it?" in page_text(app)
    app.run()  # a rerun sends nothing again
    assert len(backend.calls_to("POST", "/patient/messages")) == 1
    assert len(backend.calls_to("GET", "/patient/conversation")) == 1


def test_possible_emergency_shows_the_help_box_with_the_number(backend):
    backend.on("POST", "/patient/messages", reply(["Please call emergency services now."], emergency=True))
    app = started_app(backend)
    app.chat_input[0].set_value("Severe chest pain").run()
    no_exceptions(app)
    assert text(Language.ENGLISH, Text.EMERGENCY_TITLE) in page_text(app)
    assert [element.proto.url for element in app.get("link_button")] == ["tel:1122"]


def test_busy_turn_shows_a_calm_message(backend):
    backend.fail("POST", "/patient/messages", 409, "turn_in_progress", "Your last message is still being answered.")
    app = started_app(backend)
    app.chat_input[0].set_value("hello").run()
    no_exceptions(app)
    assert text(Language.ENGLISH, Text.BUSY) in page_text(app)


def test_finishing_reply_shows_thanks_and_forgets_the_link(backend):
    backend.on("POST", "/patient/messages", reply(["Thank you, your doctor will read this."], finished=True))
    app = started_app(backend)
    app.chat_input[0].set_value("No, that is all").run()
    no_exceptions(app)
    assert text(Language.ENGLISH, Text.THANK_YOU_BODY) in page_text(app)
    assert TOKEN_KEY not in app.session_state


def test_ended_link_shows_one_calm_message(backend):
    backend.fail("GET", "/patient/session", 401, "intake_link_invalid", "This link is no longer active.")
    app = patient_app().run()
    no_exceptions(app)
    assert text(Language.ENGLISH, Text.LINK_ENDED) in page_text(app)


def test_page_without_a_link_explains_in_three_languages(backend):
    app = patient_app(token=None).run()
    no_exceptions(app)
    shown = page_text(app)
    assert all(text(language, Text.NO_LINK) in shown for language in Language)
    assert backend.calls == []


def test_spoken_answer_is_checked_then_sent_as_voice(backend):
    backend.on("POST", "/patient/voice/transcribe", {"text": "Mujhe do din se sar dard hai"})
    backend.on("POST", "/patient/messages", reply(["Dard kahan hai?"]))
    app = started_app(backend)
    app.audio_input[0].set_value(("answer.wav", b"RIFF\x00\x00\x00\x00WAVEdata", "audio/wav")).run()
    no_exceptions(app)
    transcribe = backend.calls_to("POST", "/patient/voice/transcribe")
    assert len(transcribe) == 1 and transcribe[0].data.startswith(b"RIFF")
    assert app.text_area[0].value == "Mujhe do din se sar dard hai"
    assert not backend.calls_to("POST", "/patient/messages")  # nothing is sent before the patient checks it
    app.text_area[0].input("Mujhe do din se sar mein dard hai")
    button(app, text(Language.ENGLISH, Text.SEND_VOICE)).click().run()
    no_exceptions(app)
    assert backend.calls_to("POST", "/patient/messages")[0].json == {"text": "Mujhe do din se sar mein dard hai", "source": "voice"}
    assert len(backend.calls_to("POST", "/patient/voice/transcribe")) == 1  # the same recording is not sent twice
    assert not app.text_area  # the checked words are cleared after sending
