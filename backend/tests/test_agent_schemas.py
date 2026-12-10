"""Tests for the assistant's answer shapes, transcript, saved state and fixed texts."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.agent.schemas import (
    MAX_LIST_ITEMS,
    MAX_TEXT_CHARACTERS,
    QUESTION_PLAN,
    AnswerUpdates,
    IntakeAnswers,
    MatchKind,
    Medicine,
    MedicineMention,
    MessageSource,
    SafetyResult,
    SavedState,
    Speaker,
    dump_state,
    dump_transcript,
    known_answers_json,
    missing_fields,
    new_turn,
    read_state,
    read_transcript,
)
from app.agent.texts import CHECK_FAILED_MESSAGE, FIXED_TEXTS, TEMPLATE_QUESTIONS, FixedText
from app.db.models import IntakeLanguage

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


# --- answers ---


def test_long_texts_and_lists_are_cut_to_size():
    updates = AnswerUpdates(onset="x " * 500, allergies=[f"a{i}" for i in range(30)] + [""])
    assert len(updates.onset) == MAX_TEXT_CHARACTERS
    assert len(updates.allergies) == MAX_LIST_ITEMS


def test_blank_texts_count_as_not_given():
    assert AnswerUpdates(onset="   ", chief_complaint="").model_fields_set == set()


@pytest.mark.parametrize(
    ("given", "stored"),
    [("Sar Dard!", "sar dard"), ("chest pain 0300-1234567", "chest pain"), ("سر درد", None), ("123", None)],
)
def test_topic_keeps_only_english_letters(given, stored):
    assert AnswerUpdates(complaint_topic=given).complaint_topic == stored


@pytest.mark.parametrize(("given", "stored"), [(7, 7), ("7", 7), ("7/10", 7), ("12", None), (-1, None), ("bad", None)])
def test_severity_is_read_from_numbers_and_text(given, stored):
    assert AnswerUpdates(severity=given).severity == stored


def test_unknown_keys_are_ignored_in_updates_but_refused_in_stored_answers():
    assert AnswerUpdates.model_validate({"onset": "kal", "diagnosis": "x"}).onset == "kal"
    with pytest.raises(ValidationError):
        IntakeAnswers.model_validate({"diagnosis": "x"})


def test_stored_answers_cannot_be_changed_in_place():
    answers = IntakeAnswers(onset="kal")
    with pytest.raises(ValidationError):
        answers.onset = "aaj"


def test_missing_fields_follow_the_plan_and_skip_what_is_known():
    assert missing_fields(IntakeAnswers()) == list(QUESTION_PLAN)
    answers = IntakeAnswers(chief_complaint="headache", onset="2 days", allergies=[])
    missing = missing_fields(answers, skipped=frozenset({"location"}))
    assert missing[0] == "character"
    assert {"chief_complaint", "onset", "allergies", "location"}.isdisjoint(missing)


def test_an_empty_list_means_the_patient_said_none():
    assert "allergies" not in missing_fields(IntakeAnswers(allergies=[]))
    assert "allergies" in missing_fields(IntakeAnswers(allergies=None))


def test_known_answers_json_leaves_out_empty_fields():
    answers = IntakeAnswers(onset="2 days", allergies=[])
    assert known_answers_json(answers) == '{"onset":"2 days","allergies":[]}'


# --- transcript and saved state ---


def test_transcript_round_trip():
    turns = [
        new_turn(Speaker.ASSISTANT, "Hello", NOW),
        new_turn(Speaker.PATIENT, "Sir mein dard hai", NOW, SafetyResult.SAFE, MessageSource.VOICE),
    ]
    stored = dump_transcript(turns)
    assert stored[1] == {
        "role": "patient",
        "text": "Sir mein dard hai",
        "at": "2026-12-10T09:00:00Z",
        "check": "safe",
        "source": "voice",
    }
    assert read_transcript(stored) == turns
    assert read_transcript(None) == []


def test_turns_saved_before_the_source_existed_still_read():
    stored = [{"role": "patient", "text": "Sir mein dard hai", "at": "2026-12-10T09:00:00Z", "check": "safe"}]
    assert read_transcript(stored)[0].source is None


def test_transcript_times_need_a_time_zone():
    with pytest.raises(ValidationError):
        new_turn(Speaker.PATIENT, "hi", datetime(2026, 12, 10, 9, 0))


def test_saved_state_round_trip():
    medicine = Medicine(as_said="Panadol", generic="paracetamol", match=MatchKind.EXACT)
    state = SavedState(
        answers=IntakeAnswers(onset="kal", medicines=[medicine]),
        asked_for_advice=True,
        ask_counts={"onset": 1},
        patient_turns=2,
    )
    assert read_state(dump_state(state)) == state
    assert read_state(None) == SavedState()


# --- fixed texts ---


@pytest.mark.parametrize("kind", list(FixedText))
def test_every_fixed_text_exists_in_every_language(kind):
    assert set(FIXED_TEXTS[kind]) == set(IntakeLanguage)
    assert all(text.strip() for text in FIXED_TEXTS[kind].values())


def test_check_failed_message_is_exact_in_every_language():
    assert CHECK_FAILED_MESSAGE == "We could not check your answer. If this feels urgent, call emergency services now."
    for text in FIXED_TEXTS[FixedText.CHECK_FAILED].values():
        assert text.startswith(CHECK_FAILED_MESSAGE)


def test_every_planned_field_has_a_template_question_in_every_language():
    assert set(TEMPLATE_QUESTIONS) == set(QUESTION_PLAN)
    for questions in TEMPLATE_QUESTIONS.values():
        assert set(questions) == set(IntakeLanguage)


@pytest.mark.parametrize("filler", ["unknown", "Unknown ", "N/A", "not mentioned", "-"])
def test_filler_words_for_medicine_details_count_as_not_given(filler):
    mention = MedicineMention(name="Panadol", dose=filler, how_often=filler)
    assert (mention.dose, mention.how_often) == (None, None)


def test_a_patient_saying_not_known_is_kept():
    assert MedicineMention(name="Panadol", how_often="not known").how_often == "not known"


@pytest.mark.parametrize("filler", ["not specified", "Unknown", "N/A", "not mentioned", " "])
def test_filler_in_a_text_field_counts_as_not_given(filler):
    assert AnswerUpdates(aggravating_relieving=filler, pregnancy=filler).model_dump(exclude_none=True) == {}


def test_none_stays_a_real_answer_in_a_text_field():
    assert AnswerUpdates(family_history="none").family_history == "none"


def test_none_or_filler_items_in_a_list_mean_the_patient_said_none():
    assert AnswerUpdates(allergies=["none"]).allergies == []
    assert AnswerUpdates(past_history=["asthma", "unknown"]).past_history == ["asthma"]
