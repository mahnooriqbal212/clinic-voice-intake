"""Tests for turning a patient answer into structured notes (fake model, no real calls)."""

import pytest

from app.agent.extraction import extract_answers, merge_answers
from app.agent.schemas import AnswerUpdates, IntakeAnswers, MatchKind, Medicine
from tests.fake_llm import json_reply, scripted

pytestmark = pytest.mark.anyio

QUESTION = "When did this problem start?"


def updates(**fields) -> AnswerUpdates:
    return AnswerUpdates.model_validate(fields)


# --- merging ---


def test_text_fields_are_replaced_and_the_old_answers_stay_untouched():
    current = IntakeAnswers(onset="kal", chief_complaint="headache")
    merged = merge_answers(current, updates(onset="2 days ago"))
    assert (merged.onset, merged.chief_complaint) == ("2 days ago", "headache")
    assert current.onset == "kal"


def test_lists_grow_without_repeats():
    current = IntakeAnswers(associated_symptoms=["nausea"])
    merged = merge_answers(current, updates(associated_symptoms=["Nausea", "fever"]))
    assert merged.associated_symptoms == ["nausea", "fever"]


def test_none_said_later_does_not_erase_earlier_items():
    merged = merge_answers(IntakeAnswers(allergies=["penicillin"]), updates(allergies=[]))
    assert merged.allergies == ["penicillin"]


def test_none_said_first_is_recorded_as_an_empty_list():
    assert merge_answers(IntakeAnswers(), updates(allergies=[])).allergies == []


def test_medicines_are_normalized_and_a_repeat_replaces_the_older_entry():
    current = merge_answers(IntakeAnswers(), updates(medicines=[{"name": "Panadol", "dose": "1 goli"}]))
    merged = merge_answers(current, updates(medicines=[{"name": "panadol tablet", "dose": "2 goli"}, {"name": "Risek"}]))
    assert [(m.as_said, m.generic, m.match, m.dose) for m in merged.medicines] == [
        ("panadol tablet", "paracetamol", MatchKind.EXACT, "2 goli"),
        ("Risek", "omeprazole", MatchKind.EXACT, None),
    ]


def test_no_medicines_said_later_keeps_the_list():
    medicine = Medicine(as_said="Panadol", generic="paracetamol", match=MatchKind.EXACT)
    assert merge_answers(IntakeAnswers(medicines=[medicine]), updates(medicines=[])).medicines == [medicine]


def test_fields_sent_as_null_change_nothing():
    merged = merge_answers(IntakeAnswers(onset="kal"), updates(onset=None))
    assert merged.onset == "kal"


# --- the model call ---


async def test_a_reply_updates_the_answers_and_the_flags():
    reply = json_reply(
        updates={"onset": "2 days ago", "complaint_topic": "Headache", "severity": "6/10"},
        wants_to_stop=False,
        asked_for_advice=True,
    )
    result = await extract_answers(QUESTION, "do din se, kya dawa lun?", IntakeAnswers(), scripted(reply))
    assert (result.answers.onset, result.answers.complaint_topic, result.answers.severity) == ("2 days ago", "headache", 6)
    assert (result.asked_for_advice, result.wants_to_stop, result.understood) == (True, False, True)


async def test_wanting_to_stop_is_reported():
    reply = json_reply(updates={}, wants_to_stop=True, asked_for_advice=False)
    result = await extract_answers(QUESTION, "bas, itna hi", IntakeAnswers(), scripted(reply))
    assert result.wants_to_stop is True


async def test_unknown_fields_from_the_model_are_ignored():
    reply = json_reply(updates={"onset": "kal", "diagnosis": "migraine"})
    result = await extract_answers(QUESTION, "kal se", IntakeAnswers(), scripted(reply))
    assert result.answers.onset == "kal"
    assert "migraine" not in result.answers.model_dump_json()


async def test_a_failed_model_leaves_the_answers_unchanged():
    current = IntakeAnswers(onset="kal")
    result = await extract_answers(QUESTION, "kal se", current, scripted("not json", "not json"))
    assert result.answers is current
    assert (result.understood, result.wants_to_stop, result.asked_for_advice) == (False, False, False)


async def test_no_api_key_leaves_the_answers_unchanged():
    result = await extract_answers(QUESTION, "kal se", IntakeAnswers())
    assert result.understood is False


async def test_the_prompt_carries_only_known_answers_question_and_answer():
    model = scripted(json_reply(updates={}))
    await extract_answers(QUESTION, "kal se", IntakeAnswers(chief_complaint="headache"), model)
    human = model.human_text()
    assert human == (
        'Known so far: {"chief_complaint":"headache"}\n'
        f"Question asked: {QUESTION}\n"
        "Patient answer: <<<kal se>>>"
    )
    system = model.system_text()
    assert "Never say what illness" in system and "complaint_topic" in system and "wants_to_stop" in system
