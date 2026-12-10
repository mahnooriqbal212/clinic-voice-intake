"""Tests for the patient conversation endpoints on the real app (real Postgres and Redis, scripted models)."""

import pytest
from sqlalchemy import select, text

from app.agent.schemas import MessageSource, SafetyResult, Speaker, read_state, read_transcript
from app.agent.summary import STRUCTURED_ANSWERS_MODEL, EndReason, SummaryDraft
from app.agent.texts import CHECK_FAILED_MESSAGE, FixedText, fixed_text
from app.config import get_settings
from app.db.models import ActorRole, AuditAction, IntakeLanguage, IntakeStatus, Summary
from app.routers.patient import get_agent_tools
from app.services.consent import CONSENT_VERSION
from app.services.conversation import MESSAGES_PREFIX, TURN_LOCK_PREFIX, TURN_LOCK_SECONDS
from app.services.intake_links import INTAKE_TARGET
from tests.agent_helpers import FakeAgent
from tests.auth_helpers import intake_header
from tests.db_rows import add_patient_link, audit_entries
from tests.fake_llm import json_reply, provider_timeout

pytestmark = pytest.mark.anyio

CONVERSATION = "/patient/conversation"
MESSAGES = "/patient/messages"
FINISH = "/patient/finish"
ROMAN = IntakeLanguage.ROMAN_URDU


@pytest.fixture
def agent(app_client) -> FakeAgent:
    """Scripted models for every request of the test (the app_client fixture clears the override after)."""
    from app.main import app

    fake = FakeAgent()
    app.dependency_overrides[get_agent_tools] = fake.tools
    return fake


@pytest.fixture
async def started(app_client, db):
    """An intake whose patient accepted the consent in Roman Urdu: (intake, headers)."""
    intake, token = await add_patient_link(db)
    headers = intake_header(token)
    response = await app_client.post(
        "/patient/consent", headers=headers, json={"consent_version": CONSENT_VERSION, "language": ROMAN}
    )
    assert response.status_code == 200
    return intake, headers


async def send(client, headers, message="Sar mein dard hai"):
    return await client.post(MESSAGES, headers=headers, json={"text": message})


async def safety_entries(db, action):
    return [entry for entry in await audit_entries(db) if entry.action == action]


# --- the conversation so far ---


async def test_consent_starts_the_conversation_with_the_greeting(app_client, started):
    _intake, headers = started

    response = await app_client.get(CONVERSATION, headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "in_progress"
    assert [(m["role"], m["text"]) for m in body["messages"]] == [("assistant", fixed_text(FixedText.GREETING, ROMAN))]
    assert set(body["messages"][0]) == {"role", "text", "at"}


async def test_conversation_needs_consent(app_client, db, agent):
    _intake, token = await add_patient_link(db)
    for method, path in (("GET", CONVERSATION), ("POST", MESSAGES), ("POST", FINISH)):
        response = await app_client.request(method, path, headers=intake_header(token), json={"text": "hi"})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "consent_required"


# --- one message ---


async def test_a_message_gets_the_next_question_and_is_saved_encrypted(app_client, db, started, agent):
    intake, headers = started
    agent.script_turn(updates={"chief_complaint": "headache", "complaint_topic": "headache"}, question="Kab se hai?")

    response = await send(app_client, headers)

    assert response.status_code == 200
    body = response.json()
    assert [(m["role"], m["text"]) for m in body["replies"]] == [("assistant", "Kab se hai?")]
    assert body["status"] == "in_progress"
    assert body["finished"] is False and body["show_emergency_help"] is False

    await db.refresh(intake)
    turns = read_transcript(intake.transcript)
    assert [(turn.role, turn.text, turn.check) for turn in turns[1:]] == [
        (Speaker.PATIENT, "Sar mein dard hai", SafetyResult.SAFE),
        (Speaker.ASSISTANT, "Kab se hai?", None),
    ]
    assert read_state(intake.agent_state).answers.chief_complaint == "headache"
    raw = (await db.execute(text("SELECT transcript, agent_state FROM intake_sessions WHERE id = :id"), {"id": intake.id})).one()
    assert "Sar mein dard" not in raw.transcript and "headache" not in raw.agent_state


@pytest.mark.parametrize(("sent", "saved"), [({}, MessageSource.TYPED), ({"source": "voice"}, MessageSource.VOICE)])
async def test_the_saved_answer_records_how_it_was_given(app_client, db, started, agent, sent, saved):
    intake, headers = started
    agent.script_turn()

    response = await app_client.post(MESSAGES, headers=headers, json={"text": "Sar mein dard hai", **sent})

    assert response.status_code == 200
    assert "source" not in response.json()["replies"][0]
    await db.refresh(intake)
    assert read_transcript(intake.transcript)[1].source is saved


async def test_an_unknown_source_is_refused(app_client, started, agent):
    _intake, headers = started

    response = await app_client.post(MESSAGES, headers=headers, json={"text": "hi", "source": "telepathy"})

    assert response.status_code == 422


async def test_the_conversation_reply_shows_every_message_but_never_the_check(app_client, started, agent):
    _intake, headers = started
    agent.script_turn(question="Kab se hai?")
    await send(app_client, headers)

    messages = (await app_client.get(CONVERSATION, headers=headers)).json()["messages"]

    assert [m["role"] for m in messages] == ["assistant", "patient", "assistant"]
    assert all(set(m) == {"role", "text", "at"} for m in messages)


@pytest.mark.parametrize(
    "body", [{"text": ""}, {"text": "   "}, {"text": "x" * 1001}, {"text": "hi", "extra": 1}, {}], ids=["empty", "spaces", "too long", "extra field", "missing"]
)
async def test_bad_message_bodies_are_refused(app_client, started, agent, body):
    _intake, headers = started
    assert (await app_client.post(MESSAGES, headers=headers, json=body)).status_code == 422
    assert agent.emergency.calls == 0


# --- safety ---


async def test_an_emergency_shows_the_fixed_message_and_is_recorded(app_client, db, started, agent):
    intake, headers = started
    agent.script_turn(emergency=True, question="Dard kahan hai?")

    body = (await send(app_client, headers, "seene mein bohat dard aur saans nahi aa rahi")).json()

    assert [m["text"] for m in body["replies"]] == [fixed_text(FixedText.EMERGENCY, ROMAN), "Dard kahan hai?"]
    assert body["show_emergency_help"] is True
    await db.refresh(intake)
    first_time = intake.emergency_detected_at
    assert first_time is not None
    [entry] = await safety_entries(db, AuditAction.EMERGENCY_DETECTED)
    assert (entry.actor_role, entry.user_id, entry.target_type, entry.target_id) == (
        ActorRole.SYSTEM, None, INTAKE_TARGET, intake.id
    )

    agent.script_turn(emergency=True, question="Aur kuch?")
    await send(app_client, headers, "ab bhi dard hai")
    await db.refresh(intake)
    assert intake.emergency_detected_at == first_time  # the first detection time is kept
    assert len(await safety_entries(db, AuditAction.EMERGENCY_DETECTED)) == 2


async def test_a_failed_check_shows_the_exact_message_and_the_intake_continues(app_client, db, started, agent):
    intake, headers = started
    agent.emergency.outcomes.extend([provider_timeout(), provider_timeout()])
    agent.extraction.outcomes.append(json_reply(updates={"chief_complaint": "headache"}))
    agent.question.outcomes.append(json_reply(question="Kab se hai?"))

    body = (await send(app_client, headers)).json()

    assert body["replies"][0]["text"].startswith(CHECK_FAILED_MESSAGE)
    assert body["replies"][-1]["text"] == "Kab se hai?"
    assert body["show_emergency_help"] is True
    await db.refresh(intake)
    assert intake.emergency_detected_at is None
    assert read_transcript(intake.transcript)[1].check is SafetyResult.FAILED
    assert len(await safety_entries(db, AuditAction.SAFETY_CHECK_FAILED)) == 1


async def test_asking_for_advice_gets_the_fixed_refusal(app_client, started, agent):
    _intake, headers = started
    agent.script_turn(asked_for_advice=True, question="Kab se hai?")

    body = (await send(app_client, headers, "mujhe kaunsi dawai leni chahiye?")).json()

    assert [m["text"] for m in body["replies"]] == [fixed_text(FixedText.ADVICE_REFUSAL, ROMAN), "Kab se hai?"]


# --- finishing ---


async def test_finish_completes_the_intake_with_a_summary_and_closes_the_link(app_client, db, started, agent):
    intake, headers = started
    agent.script_turn(updates={"chief_complaint": "headache"}, question="Kab se hai?")
    await send(app_client, headers)
    agent.summary.outcomes.append(json_reply(overview="The patient reports a headache."))

    response = await app_client.post(FINISH, headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["finished"] is True and body["status"] == "completed"
    assert [m["text"] for m in body["replies"]] == [fixed_text(FixedText.CLOSING, ROMAN)]
    await db.refresh(intake)
    assert intake.status is IntakeStatus.COMPLETED and intake.completed_at is not None
    summary = (await db.execute(select(Summary).where(Summary.intake_session_id == intake.id))).scalar_one()
    draft = SummaryDraft.model_validate(summary.ai_draft)
    assert draft.overview == "The patient reports a headache."
    assert draft.end_reason is EndReason.FINISH_PRESSED
    assert summary.content == summary.ai_draft
    assert summary.ai_model == "openai:gpt-5.4-mini"
    [entry] = await safety_entries(db, AuditAction.INTAKE_COMPLETED)
    assert (entry.actor_role, entry.target_id) == (ActorRole.PATIENT, intake.id)
    assert (await app_client.get("/patient/session", headers=headers)).status_code == 401


async def test_finish_before_any_answer_still_gives_the_doctor_a_draft(app_client, db, started, agent):
    intake, headers = started
    assert (await app_client.post(FINISH, headers=headers)).json()["finished"] is True
    summary = (await db.execute(select(Summary).where(Summary.intake_session_id == intake.id))).scalar_one()
    assert summary.ai_model == STRUCTURED_ANSWERS_MODEL
    assert agent.summary.calls == 0


async def test_the_message_limit_of_patient_turns_completes_the_intake(app_client, db, started, agent, monkeypatch):
    _intake, headers = started
    monkeypatch.setenv("INTAKE_MAX_PATIENT_TURNS", "1")
    get_settings.cache_clear()
    agent.max_patient_turns = 1
    agent.script_turn(question=None)
    agent.summary.outcomes.append(json_reply(overview="The patient reports a headache."))

    body = (await send(app_client, headers)).json()

    assert body["finished"] is True
    assert body["replies"][-1]["text"] == fixed_text(FixedText.CLOSING, ROMAN)


# --- the turn lock and the message limit ---


async def test_a_second_message_while_one_is_running_is_refused(app_client, started, agent, redis):
    intake, headers = started
    await redis.set(f"{TURN_LOCK_PREFIX}:{intake.id}", "someone-else", ex=TURN_LOCK_SECONDS)

    response = await send(app_client, headers)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "turn_in_progress"
    assert agent.emergency.calls == 0
    assert await redis.get(f"{TURN_LOCK_PREFIX}:{intake.id}") == "someone-else"  # never removes another's lock


async def test_the_turn_lock_is_removed_after_each_turn(app_client, started, agent, redis):
    intake, headers = started
    agent.script_turn()
    assert (await send(app_client, headers)).status_code == 200
    assert await redis.exists(f"{TURN_LOCK_PREFIX}:{intake.id}") == 0


async def test_messages_per_intake_are_limited(app_client, started, agent, redis, monkeypatch):
    intake, headers = started
    monkeypatch.setenv("PATIENT_MAX_MESSAGES", "1")
    get_settings.cache_clear()
    agent.script_turn()
    assert (await send(app_client, headers)).status_code == 200

    response = await send(app_client, headers)

    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) >= 1
    key = f"{MESSAGES_PREFIX}:{intake.id}"
    assert await redis.get(key) == "2"
    assert 0 < await redis.ttl(key) <= get_settings().patient_window_minutes * 60


async def test_reading_the_conversation_is_not_counted_as_a_message(app_client, started, redis):
    intake, headers = started
    await app_client.get(CONVERSATION, headers=headers)
    assert await redis.exists(f"{MESSAGES_PREFIX}:{intake.id}") == 0


# --- withdrawal while the models are working ---


async def test_withdrawal_during_a_turn_means_nothing_is_saved(app_client, db, started, agent):
    intake, headers = started
    agent.script_turn(updates={"chief_complaint": "headache", "complaint_topic": "headache"})

    async def withdraw_meanwhile(topic):
        await db.execute(
            text("UPDATE intake_sessions SET status = 'withdrawn', transcript = NULL, agent_state = NULL WHERE id = :id"),
            {"id": intake.id},
        )
        return []

    agent.search = withdraw_meanwhile

    response = await send(app_client, headers)

    assert response.status_code == 401
    await db.refresh(intake)
    assert intake.status is IntakeStatus.WITHDRAWN
    assert intake.transcript is None and intake.agent_state is None
