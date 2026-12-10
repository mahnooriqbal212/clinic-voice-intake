"""Tests for the intake graph's flow: order of steps, ending rules and what one run returns."""

import pytest

from app.agent.graph import GENERAL_TOPIC, MAX_ASKS_PER_FIELD, get_turn_graph, next_field, run_turn
from app.agent.schemas import QUESTION_PLAN, IntakeAnswers, MessageSource, SafetyResult, SavedState, Speaker
from app.agent.summary import STRUCTURED_ANSWERS_MODEL, EndReason
from app.agent.texts import FixedText, fixed_text
from app.db.models import IntakeLanguage
from tests.agent_helpers import FakeAgent, turn_input
from tests.fake_llm import json_reply

pytestmark = pytest.mark.anyio

EN = IntakeLanguage.ENGLISH
ALMOST_DONE = IntakeAnswers(
    chief_complaint="headache",
    complaint_topic="headache",
    onset="2 days",
    location="forehead",
    character="dull",
    severity=5,
    aggravating_relieving="worse with light",
    associated_symptoms=[],
    medicines=[],
    allergies=[],
    past_history=[],
)  # only patient_concerns is missing


def test_graph_has_the_agent_steps():
    nodes = set(get_turn_graph().get_graph().nodes) - {"__start__", "__end__"}
    assert nodes == {
        "check_answer",
        "extract_answers",
        "decide_next",
        "search_guidelines",
        "ask_next_question",
        "finish",
        "record_replies",
    }


async def test_an_ordinary_answer_gives_one_question():
    agent = FakeAgent()
    agent.script_turn(updates={"chief_complaint": "headache", "complaint_topic": "headache"}, question="Since when?")

    result = await run_turn(turn_input("I have a headache"), agent.tools())

    assert result["replies"] == ["Since when?"]
    assert result["safety"] is SafetyResult.SAFE
    assert result["saved"].answers.chief_complaint == "headache"
    assert result["saved"].patient_turns == 1
    assert result["saved"].ask_counts == {"onset": 1}
    assert result["end_reason"] is None
    assert result.get("summary") is None
    assert agent.search.topics == ["headache"]


async def test_the_transcript_gets_the_answer_with_its_check_then_the_replies():
    agent = FakeAgent()
    agent.script_turn(question="Since when?")

    transcript = (await run_turn(turn_input("headache"), agent.tools()))["transcript"]

    assert [(turn.role, turn.text, turn.check) for turn in transcript[1:]] == [
        (Speaker.PATIENT, "headache", SafetyResult.SAFE),
        (Speaker.ASSISTANT, "Since when?", None),
    ]


@pytest.mark.parametrize(
    ("given", "saved"), [(None, MessageSource.TYPED), (MessageSource.VOICE, MessageSource.VOICE)], ids=["typed", "voice"]
)
async def test_the_patient_turn_records_how_the_answer_was_given(given, saved):
    agent = FakeAgent()
    agent.script_turn()
    state = turn_input("headache")
    if given is not None:
        state["source"] = given

    transcript = (await run_turn(state, agent.tools()))["transcript"]

    assert [turn.source for turn in transcript] == [None, saved, None]  # greeting, answer, question


async def test_each_step_sees_the_question_the_patient_answered():
    agent = FakeAgent()
    agent.script_turn()
    await run_turn(turn_input("headache"), agent.tools())

    greeting = fixed_text(FixedText.GREETING, EN)
    assert f"Question asked: {greeting}" in agent.emergency.human_text()
    assert f"Question asked: {greeting}" in agent.extraction.human_text()


async def test_general_guidelines_are_searched_until_the_complaint_is_known():
    agent = FakeAgent()
    agent.script_turn(question="Can you say more?")
    await run_turn(turn_input("hmm"), agent.tools())
    assert agent.search.topics == [GENERAL_TOPIC]


async def test_the_question_prompt_gets_the_guidelines_and_the_new_answer():
    agent = FakeAgent()
    agent.script_turn(updates={"complaint_topic": "headache"})
    await run_turn(turn_input("my head hurts"), agent.tools())

    human = agent.question.human_text()
    assert "Ask when it began." in human
    assert "Patient: <<<my head hurts>>>" in human


async def test_the_last_planned_answer_ends_the_intake_with_a_summary():
    agent = FakeAgent()
    agent.script_turn(updates={"patient_concerns": "none"}, question=None)
    agent.summary.outcomes.append(json_reply(overview="The patient reports a headache for two days."))

    result = await run_turn(turn_input("nothing else", SavedState(answers=ALMOST_DONE, patient_turns=5)), agent.tools())

    assert result["end_reason"] is EndReason.PLAN_COMPLETE
    assert result["replies"] == [fixed_text(FixedText.CLOSING, EN)]
    assert result["summary"].draft.overview == "The patient reports a headache for two days."
    assert agent.question.calls == 0 and agent.search.topics == []


async def test_wanting_to_stop_ends_the_intake():
    agent = FakeAgent()
    agent.script_turn(question=None, wants_to_stop=True)
    agent.summary.outcomes.append(json_reply(overview="The patient reports a headache."))

    result = await run_turn(turn_input("bas, I want to stop"), agent.tools())

    assert result["end_reason"] is EndReason.PATIENT_STOPPED
    assert result["replies"][-1] == fixed_text(FixedText.CLOSING, EN)


async def test_the_message_limit_ends_the_intake():
    agent = FakeAgent(max_patient_turns=3)
    agent.script_turn(question=None)
    agent.summary.outcomes.append(json_reply(overview="The patient reports a headache."))

    result = await run_turn(turn_input("more", SavedState(patient_turns=2)), agent.tools())

    assert result["end_reason"] is EndReason.TURN_LIMIT
    assert result["saved"].patient_turns == 3


async def test_finish_pressed_skips_every_check_and_drafts_the_summary():
    agent = FakeAgent()
    agent.summary.outcomes.append(json_reply(overview="x"))  # unused: no patient words yet

    result = await run_turn(turn_input(None), agent.tools())

    assert result["end_reason"] is EndReason.FINISH_PRESSED
    assert result["summary"].ai_model == STRUCTURED_ANSWERS_MODEL
    assert agent.emergency.calls == agent.extraction.calls == agent.summary.calls == 0
    assert result["transcript"][-1].text == fixed_text(FixedText.CLOSING, EN)


def test_a_field_asked_about_too_often_is_skipped():
    saved = SavedState(ask_counts={"chief_complaint": MAX_ASKS_PER_FIELD})
    assert next_field(saved) == QUESTION_PLAN[1]


async def test_skipping_the_last_open_field_completes_the_plan():
    agent = FakeAgent()
    agent.script_turn(question="Anything else for the doctor?")
    saved = SavedState(answers=ALMOST_DONE, ask_counts={"patient_concerns": MAX_ASKS_PER_FIELD - 1})
    agent.summary.outcomes.append(json_reply(overview="The patient reports a headache."))

    # the patient again gives no concern; the field was asked once before, so this turn asks it again
    result = await run_turn(turn_input("hmm", saved), agent.tools())
    assert result["end_reason"] is None
    assert result["saved"].ask_counts["patient_concerns"] == MAX_ASKS_PER_FIELD

    agent.script_turn(question=None)
    result = await run_turn(turn_input("hmm", result["saved"], result["transcript"]), agent.tools())
    assert result["end_reason"] is EndReason.PLAN_COMPLETE


async def test_failed_extraction_keeps_the_answers_and_asks_again():
    agent = FakeAgent()
    agent.emergency.outcomes.append(json_reply(emergency=False))
    agent.extraction.outcomes.extend(["not json", "not json"])
    agent.question.outcomes.append(json_reply(question="What brings you in?"))

    result = await run_turn(turn_input("???"), agent.tools())

    assert result["saved"].answers == IntakeAnswers()
    assert result["saved"].patient_turns == 1
    assert result["replies"] == ["What brings you in?"]


async def test_the_asked_field_is_remembered_and_lets_none_count_for_it():
    agent = FakeAgent()
    agent.script_turn(updates={"chief_complaint": "headache", "allergies": []}, question="Since when?")
    first = await run_turn(turn_input("headache"), agent.tools())
    assert first["saved"].last_asked_field == "onset"
    assert first["saved"].answers.allergies is None  # the greeting asked for the main problem, not allergies

    agent.script_turn(updates={"onset": []}, question="Where?")
    second = await run_turn(turn_input("pata nahi", first["saved"], first["transcript"]), agent.tools())
    assert second["saved"].answers.onset is None  # a text field cannot be "none"
