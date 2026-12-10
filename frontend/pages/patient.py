"""The patient's intake page, opened only through the link the clinic sends (/patient_intake?t=...).

Steps: choose a language and accept the consent, then answer the assistant by typing or speaking, then finish.
Every answer is checked for an emergency by the backend; when an answer may describe one, a clear help box with
the emergency number appears. The page never shows the patient's notes, check results or summary.

A message is sent only once: the answer is put aside as "pending", the page reruns, and the pending answer is sent
with the input switched off until the reply arrives. Replies are kept for this tab, so a rerun sends nothing.
"""

from datetime import UTC, datetime
from typing import Any

import streamlit as st

from ui.api import TIMED_OUT, ApiError, Wait
from ui.components import demo_footer, show_text
from ui.dates import show_moment
from ui.labels import Language
from ui.memory import forget, remember, remembered
from ui.patient_link import capture_link_token, forget_link, link_token, patient_call
from ui.patient_texts import LANGUAGE_NAMES, RIGHT_TO_LEFT, Text, as_language, error_text, text
from ui.settings import get_settings

SESSION = "patient:session"
CONVERSATION = "patient:conversation"
LANGUAGE_CHOICE = "patient:language_choice"
PENDING = "patient:pending"
EMERGENCY = "patient:emergency"
NOTICE = "patient:notice"
SLOW = "patient:slow"
ENDING = "patient:ending"
CHAT_INPUT = "patient:chat_input"
CLIP_ROUND = "patient:clip_round"
LAST_CLIP = "patient:last_clip"
VOICE_TEXT = "patient:voice_text"
VOICE_NOTICE = "patient:voice_notice"
VOICE_RESET = "patient:voice_reset"

MAX_ANSWER_CHARACTERS = 1000  # the backend's limit for one answer
RECORDING_SAMPLE_RATE = 16000  # small WAV files, plenty for speech
ASSISTANT_AVATAR = ":material/medical_services:"
PATIENT_AVATAR = ":material/person:"
ANSWER, FINISH = "answer", "finish"
FINISHED, WITHDRAWN = "finished", "withdrawn"
LINK_ERRORS = frozenset({"intake_link_invalid", "consent_required"})
RETRYABLE_ERRORS = frozenset({"connection_failed", TIMED_OUT, "service_unavailable", "too_many_requests"})
LANGUAGE_LABEL = "Language · زبان · Zaban"


# --- small helpers ---


def is_rtl(language: Language) -> bool:
    return language in RIGHT_TO_LEFT


def say(language: Language, key: Text, **values: str) -> None:
    """One sentence of the page in the patient's language (right to left for Urdu)."""
    show_text(text(language, key, **values), right_to_left=is_rtl(language))


def patient_notice(message: str, language: Language, kind: str = "info") -> None:
    """A calm message box. Urdu is shown right to left inside a bordered box."""
    if is_rtl(language):
        with st.container(border=True):
            show_text(message, right_to_left=True)
        return
    box = {"info": st.info, "warning": st.warning, "success": st.success}[kind]
    box(message, icon={"info": ":material/info:", "warning": ":material/schedule:", "success": ":material/check_circle:"}[kind])


def show_title(language: Language) -> None:
    st.title(text(language, Text.TITLE))


def show_visit_line(session: dict[str, Any], language: Language) -> None:
    when = show_moment(session["visit_starts_at"])
    st.caption(text(language, Text.VISIT, doctor=session["doctor_name"], when=when))


def show_message(message: dict[str, Any]) -> None:
    if message["role"] == "assistant":
        with st.chat_message("assistant", avatar=ASSISTANT_AVATAR):
            show_text(message["text"])
    else:
        with st.chat_message("user", avatar=PATIENT_AVATAR):
            show_text(message["text"])


def show_emergency_help(language: Language) -> None:
    """The help box: calm words, a very clear call button with the emergency number."""
    number = get_settings().emergency_number
    st.error(text(language, Text.EMERGENCY_BODY), title=text(language, Text.EMERGENCY_TITLE), icon=":material/emergency:")
    st.link_button(text(language, Text.CALL, number=number), f"tel:{number}", type="primary", icon=":material/call:", width="stretch")


# --- loading ---


def load_session() -> dict[str, Any]:
    return patient_call("GET", "/patient/session")


def load_conversation() -> dict[str, Any]:
    return patient_call("GET", "/patient/conversation")


def show_link_problem(error: ApiError, language: Language) -> None:
    """Why the page cannot go on, with a Try again button when waiting may help."""
    if error.code in RETRYABLE_ERRORS:
        patient_notice(error_text(language, error), language, "warning")
        st.button(text(language, Text.TRY_AGAIN), icon=":material/refresh:", on_click=forget, args=(SESSION, CONVERSATION))
        return
    patient_notice(error_text(language, error), language)


# --- consent ---


def choose_language() -> Language:
    choice = st.segmented_control(
        LANGUAGE_LABEL,
        options=list(Language),
        format_func=LANGUAGE_NAMES.get,
        key=LANGUAGE_CHOICE,
        default=Language.ENGLISH,
        required=True,
    )
    return as_language(choice)


def accept_consent(session: dict[str, Any], language: Language) -> None:
    try:
        with st.spinner(text(language, Text.STARTING)):
            reply = patient_call(
                "POST", "/patient/consent", json={"consent_version": session["consent_version"], "language": language}
            )
    except ApiError as error:
        if error.code == "conflict":  # the consent wording changed: show the new text
            forget(SESSION)
            st.rerun()
        patient_notice(error_text(language, error), language, "warning")
        return
    remember(SESSION, reply)
    forget(CONVERSATION)
    st.rerun()


def show_consent(session: dict[str, Any]) -> None:
    language = choose_language()
    show_title(language)
    show_visit_line(session, language)
    st.subheader(text(language, Text.CONSENT_HEADING))
    with st.container(border=True):
        show_text(session["consent_texts"][language], right_to_left=is_rtl(language))
    if st.button(text(language, Text.AGREE), type="primary", icon=":material/check:", width="stretch"):
        accept_consent(session, language)
    demo_footer()


# --- sending answers ---


def now_text() -> str:
    return datetime.now(UTC).isoformat()


def record_reply(pending: dict[str, Any], reply: dict[str, Any], language: Language) -> None:
    """Keep the new messages (no extra call to read the conversation again) and the help-box state."""
    conversation = st.session_state.get(CONVERSATION)
    if conversation is not None:
        if pending["kind"] == ANSWER:
            conversation["messages"].append({"role": "patient", "text": pending["text"], "at": now_text()})
        conversation["messages"].extend(reply["replies"])
    st.session_state[EMERGENCY] = reply["show_emergency_help"]
    if reply["finished"]:
        st.session_state[ENDING] = {
            "kind": FINISHED,
            "language": language,
            "replies": reply["replies"],
            "emergency": reply["show_emergency_help"],
        }
        forget_link()


def record_turn_error(error: ApiError, language: Language) -> None:
    """Keep a calm message for the next run. When the answer may have been saved anyway (slow or busy), the
    conversation is read again, so the page shows what really happened."""
    if error.code in LINK_ERRORS:
        forget(SESSION, CONVERSATION)
        return
    if error.code in (TIMED_OUT, "turn_in_progress"):
        forget(CONVERSATION)
        st.session_state[SLOW] = True
    st.session_state[NOTICE] = error_text(language, error)


def send_pending(pending: dict[str, Any], language: Language) -> None:
    """Send the answer (or the Finish request) once, and keep the outcome."""
    st.session_state.pop(PENDING, None)
    try:
        if pending["kind"] == ANSWER:
            body = {"text": pending["text"], "source": pending["source"]}
            reply = patient_call("POST", "/patient/messages", json=body, wait=Wait.TURN)
        else:
            reply = patient_call("POST", "/patient/finish", wait=Wait.TURN)
    except ApiError as error:
        record_turn_error(error, language)
        return
    record_reply(pending, reply, language)


def process_pending(pending: dict[str, Any], language: Language) -> None:
    """Show the answer at once, wait for the assistant, then redraw the page."""
    if pending["kind"] == ANSWER:
        with st.chat_message("user", avatar=PATIENT_AVATAR):
            show_text(pending["text"])
    waiting_text = text(language, Text.THINKING if pending["kind"] == ANSWER else Text.FINISHING)
    with st.chat_message("assistant", avatar=ASSISTANT_AVATAR), st.spinner(waiting_text):
        send_pending(pending, language)
    st.rerun()


def queue_answer(answer: str, source: str) -> None:
    st.session_state[PENDING] = {"kind": ANSWER, "text": answer, "source": source}


def show_notice(language: Language) -> None:
    """The message kept from the last attempt, once, with a "check for a reply" button when it was slow."""
    message = st.session_state.pop(NOTICE, None)
    if message:
        patient_notice(message, language, "warning")
    if st.session_state.pop(SLOW, False):
        st.button(text(language, Text.CHECK_AGAIN), icon=":material/refresh:", on_click=forget, args=(CONVERSATION,))


# --- voice ---


def reset_voice_if_asked() -> None:
    """After a spoken answer is sent, clear the recorder and the checked words (before they are drawn)."""
    if st.session_state.pop(VOICE_RESET, False):
        forget(VOICE_TEXT, LAST_CLIP)
        st.session_state[CLIP_ROUND] = st.session_state.get(CLIP_ROUND, 0) + 1


def transcribe(audio: bytes, language: Language) -> None:
    """Turn the recording into words for the patient to check. Nothing is saved by the backend."""
    try:
        with st.spinner(text(language, Text.LISTENING)):
            reply = patient_call("POST", "/patient/voice/transcribe", audio=audio, wait=Wait.VOICE)
    except ApiError as error:
        if error.code in LINK_ERRORS:
            forget(SESSION, CONVERSATION)
            st.rerun()
        st.session_state[VOICE_NOTICE] = error_text(language, error)
        return
    st.session_state[VOICE_TEXT] = reply["text"]


def show_voice(language: Language) -> None:
    reset_voice_if_asked()
    with st.expander(text(language, Text.VOICE_HEADING), icon=":material/mic:"):
        clip = st.audio_input(
            text(language, Text.RECORD),
            sample_rate=RECORDING_SAMPLE_RATE,
            key=f"patient:clip:{st.session_state.get(CLIP_ROUND, 0)}",
        )
        if clip is not None and clip.file_id != st.session_state.get(LAST_CLIP):
            st.session_state[LAST_CLIP] = clip.file_id
            transcribe(clip.getvalue(), language)
        voice_notice = st.session_state.pop(VOICE_NOTICE, None)
        if voice_notice:
            patient_notice(voice_notice, language, "warning")
        if VOICE_TEXT in st.session_state:
            heard = st.text_area(text(language, Text.CHECK_WORDS), key=VOICE_TEXT, max_chars=MAX_ANSWER_CHARACTERS)
            if st.button(text(language, Text.SEND_VOICE), type="primary", icon=":material/send:", disabled=not heard.strip()):
                queue_answer(heard.strip(), "voice")
                st.session_state[VOICE_RESET] = True
                st.rerun()


# --- finish and withdraw ---


def finish_dialog(language: Language) -> None:
    say(language, Text.FINISH_BODY)
    yes_column, no_column = st.columns(2)
    if yes_column.button(text(language, Text.YES_FINISH), type="primary", width="stretch"):
        st.session_state[PENDING] = {"kind": FINISH}
        st.rerun()
    if no_column.button(text(language, Text.NOT_YET), width="stretch"):
        st.rerun()


def withdraw_dialog(language: Language) -> None:
    say(language, Text.WITHDRAW_BODY)
    yes_column, no_column = st.columns(2)
    if yes_column.button(text(language, Text.YES_WITHDRAW), type="primary", width="stretch"):
        try:
            patient_call("POST", "/patient/withdraw")
        except ApiError as error:
            patient_notice(error_text(language, error), language, "warning")
            return
        st.session_state[ENDING] = {"kind": WITHDRAWN, "language": language, "replies": [], "emergency": False}
        forget_link()
        st.rerun()
    if no_column.button(text(language, Text.NOT_YET), width="stretch"):
        st.rerun()


def show_actions(language: Language) -> None:
    finish_column, more_column = st.columns(2)
    if finish_column.button(text(language, Text.FINISH), icon=":material/task_alt:", width="stretch"):
        st.dialog(text(language, Text.FINISH_TITLE))(finish_dialog)(language)
    with more_column.popover(text(language, Text.MORE_OPTIONS), icon=":material/more_horiz:", width="stretch"):
        if st.button(text(language, Text.WITHDRAW), icon=":material/delete:", width="stretch"):
            st.dialog(text(language, Text.WITHDRAW_TITLE))(withdraw_dialog)(language)


# --- the conversation ---


def show_chat(session: dict[str, Any]) -> None:
    language = as_language(session.get("language"))
    show_title(language)
    show_visit_line(session, language)
    try:
        conversation = remembered(CONVERSATION, load_conversation)
    except ApiError as error:
        if error.code in LINK_ERRORS:
            forget(SESSION)
        show_link_problem(error, language)
        return
    for message in conversation["messages"]:
        show_message(message)
    pending = st.session_state.get(PENDING)
    if st.session_state.get(EMERGENCY) and pending is None:
        show_emergency_help(language)
    show_notice(language)
    answer = st.chat_input(
        text(language, Text.CHAT_PLACEHOLDER),
        key=CHAT_INPUT,
        max_chars=MAX_ANSWER_CHARACTERS,
        submit_mode="disable",
        disabled=pending is not None,
    )
    if answer and answer.strip():
        queue_answer(answer.strip(), "typed")
        st.rerun()
    if pending is not None:
        process_pending(pending, language)
        return
    show_voice(language)
    show_actions(language)
    st.caption(text(language, Text.REFRESH_NOTE))


# --- the end, and pages without a working link ---


def show_ending(ending: dict[str, Any]) -> None:
    language = as_language(ending["language"])
    show_title(language)
    for message in ending["replies"]:
        show_message(message)
    if ending["emergency"]:
        show_emergency_help(language)
    if ending["kind"] == FINISHED:
        st.subheader(text(language, Text.THANK_YOU_TITLE))
        patient_notice(text(language, Text.THANK_YOU_BODY), language, "success")
    else:
        patient_notice(text(language, Text.WITHDRAWN), language, "success")


def show_no_link() -> None:
    """No link in this tab: say so in all three languages (we do not know the patient's language yet)."""
    st.title(text(Language.ENGLISH, Text.TITLE))
    for language in Language:
        patient_notice(text(language, Text.NO_LINK), language)
    demo_footer()


def show_intake() -> None:
    language = as_language(st.session_state.get(LANGUAGE_CHOICE))
    try:
        session = remembered(SESSION, load_session)
    except ApiError as error:
        show_title(language)
        show_link_problem(error, language)
        return
    if session["consent_needed"]:
        show_consent(session)
    else:
        show_chat(session)


st.set_page_config(page_title="Before your visit", page_icon=":material/forum:", layout="centered")
capture_link_token()
if st.session_state.get(ENDING):
    show_ending(st.session_state[ENDING])
elif not link_token():
    show_no_link()
else:
    show_intake()
