"""Tests for the summary drafter (fake model, no real calls)."""

from datetime import UTC, datetime

import pytest

from app.agent.medicines import normalize_medicine
from app.agent.prompts import MAX_SUMMARY_CONVERSATION_CHARACTERS, newest_lines, summary_prompt
from app.agent.schemas import IntakeAnswers, MedicineMention, QUESTION_PLAN, SafetyResult, SavedState, Speaker, new_turn
from app.agent.summary import STRUCTURED_ANSWERS_MODEL, EndReason, SummaryDraft, draft_summary
from app.db.models import IntakeLanguage
from tests.fake_llm import json_reply, provider_timeout, scripted

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
ROMAN = IntakeLanguage.ROMAN_URDU
PANADOL = normalize_medicine(MedicineMention(name="Panadol"))
SAVED = SavedState(
    answers=IntakeAnswers(chief_complaint="headache", onset="2 days", medicines=[PANADOL]),
    patient_turns=2,
)
TRANSCRIPT = [
    new_turn(Speaker.ASSISTANT, "What brings you in?", NOW),
    new_turn(Speaker.PATIENT, "Sar mein dard hai 2 din se, Panadol li", NOW, SafetyResult.SAFE),
    new_turn(Speaker.ASSISTANT, "Where is the pain?", NOW),
    new_turn(Speaker.PATIENT, "Mathe par, aur ulti jaisa lagta hai", NOW, SafetyResult.SAFE),
]
OVERVIEW = "The patient reports a headache on the forehead for two days, with nausea."


async def summarize(model, transcript=TRANSCRIPT, saved=SAVED, end_reason=EndReason.PLAN_COMPLETE):
    return await draft_summary(transcript, saved, end_reason, ROMAN, model)


async def test_the_models_overview_and_corrections_are_used():
    model = scripted(json_reply(overview=OVERVIEW, updates={"location": "forehead", "associated_symptoms": ["nausea"]}))

    result = await summarize(model)

    assert result.ai_model == "openai:gpt-5.4-mini"
    assert result.draft.overview == OVERVIEW
    assert result.draft.answers.location == "forehead"
    assert result.draft.answers.associated_symptoms == ["nausea"]
    assert result.draft.answers.onset == "2 days"  # kept from the structured answers
    assert result.draft.answers.medicines == [PANADOL]


async def test_the_model_can_never_erase_a_known_list_item():
    model = scripted(json_reply(overview=OVERVIEW, updates={"medicines": []}))
    result = await summarize(model)
    assert result.draft.answers.medicines == [PANADOL]


async def test_the_prompt_carries_the_notes_and_the_conversation_as_data():
    model = scripted(json_reply(overview=OVERVIEW))
    await summarize(model)

    human = model.human_text()
    assert '"chief_complaint":"headache"' in human
    assert "Patient: <<<Sar mein dard hai 2 din se, Panadol li>>>" in human
    assert "Assistant: Where is the pain?" in human
    assert "not a doctor" in model.system_text()


@pytest.mark.parametrize(
    "outcomes",
    [(provider_timeout(), provider_timeout()), ("not json", "not json"), (json_reply(overview="x" * 601),) * 2],
    ids=["provider down", "not json", "overview too long"],
)
async def test_a_failed_model_gives_the_structured_answers_draft(outcomes):
    result = await summarize(scripted(*outcomes))
    assert result.ai_model == STRUCTURED_ANSWERS_MODEL
    assert result.draft.overview is None
    assert result.draft.answers == SAVED.answers


async def test_an_overview_that_looks_like_advice_is_never_used():
    model = scripted(json_reply(overview="It sounds like a migraine; you should take rest.", updates={"location": "x"}))
    result = await summarize(model)
    assert result.ai_model == STRUCTURED_ANSWERS_MODEL
    assert result.draft.overview is None
    assert result.draft.answers.location is None  # nothing from a blocked reply is kept


async def test_an_overview_reporting_the_patients_own_dose_is_kept():
    overview = "The patient says they take Panadol 500 mg twice a day and are allergic to penicillin."
    result = await summarize(scripted(json_reply(overview=overview)))
    assert result.ai_model != STRUCTURED_ANSWERS_MODEL
    assert result.draft.overview == overview


async def test_no_patient_words_means_no_model_call():
    model = scripted()
    result = await summarize(model, transcript=TRANSCRIPT[:1], saved=SavedState(), end_reason=EndReason.FINISH_PRESSED)
    assert model.calls == 0
    assert result.ai_model == STRUCTURED_ANSWERS_MODEL
    assert result.draft.unanswered == list(QUESTION_PLAN)


async def test_no_api_key_gives_the_structured_answers_draft():
    result = await draft_summary(TRANSCRIPT, SAVED, EndReason.TURN_LIMIT, ROMAN)
    assert result.ai_model == STRUCTURED_ANSWERS_MODEL


async def test_flags_and_facts_come_from_code_not_the_model():
    transcript = [
        *TRANSCRIPT,
        new_turn(Speaker.PATIENT, "seene mein dard", NOW, SafetyResult.EMERGENCY),
        new_turn(Speaker.PATIENT, "aur", NOW, SafetyResult.FAILED),
    ]
    saved = SAVED.model_copy(update={"asked_for_advice": True})
    model = scripted(json_reply(overview=OVERVIEW, flags={"emergency_detected": False}, end_reason="x"))

    draft = (await summarize(model, transcript=transcript, saved=saved, end_reason=EndReason.PATIENT_STOPPED)).draft

    assert draft.flags.emergency_detected is True
    assert draft.flags.safety_check_failed is True
    assert draft.flags.asked_for_advice is True
    assert draft.end_reason is EndReason.PATIENT_STOPPED
    assert draft.language is ROMAN
    assert "onset" not in draft.unanswered and "location" in draft.unanswered


async def test_the_draft_round_trips_through_json():
    result = await summarize(scripted(json_reply(overview=OVERVIEW)))
    stored = result.draft.to_json()
    assert SummaryDraft.model_validate(stored) == result.draft


def test_a_long_conversation_keeps_only_the_newest_lines():
    lines = [f"line {i} " + "x" * 990 for i in range(40)]
    kept = newest_lines(lines, MAX_SUMMARY_CONVERSATION_CHARACTERS)
    assert kept[-1] == lines[-1]
    assert sum(len(line) + 1 for line in kept) <= MAX_SUMMARY_CONVERSATION_CHARACTERS
    assert len(kept) < len(lines)


def test_summary_prompt_gives_patient_answers_more_room_than_recent_turn_prompts():
    long_answer = new_turn(Speaker.PATIENT, "a" * 900, NOW, SafetyResult.SAFE)
    human = summary_prompt(IntakeAnswers(), [long_answer])[1][1]
    assert "a" * 900 in human
