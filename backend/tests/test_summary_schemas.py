"""The doctor's summary models: strict checks, the doctor's words kept as typed, internal fields hidden."""

import pytest
from pydantic import ValidationError

from app.agent.schemas import AnswerFields, IntakeAnswers
from app.schemas.summaries import (
    GENERIC_NEEDED_MESSAGE,
    INTERNAL_ANSWER_FIELDS,
    MAX_DOCTOR_LIST_ITEMS,
    MAX_DOCTOR_TEXT_CHARACTERS,
    NO_GENERIC_MESSAGE,
    ReviewedAnswers,
    ReviewedMedicine,
    SummaryContent,
    SummaryEdit,
)
from tests.summary_helpers import summary_draft


def test_doctor_fields_are_the_assistant_fields_without_internal_ones():
    assistant_fields = set(AnswerFields.model_fields) | set(IntakeAnswers.model_fields)
    assert set(ReviewedAnswers.model_fields) == assistant_fields - INTERNAL_ANSWER_FIELDS


def test_a_stored_ai_draft_reads_as_doctor_content_without_the_search_topic():
    content = SummaryContent.from_stored(summary_draft())
    assert content.answers.chief_complaint == "Headache"
    assert "complaint_topic" not in content.to_json()["answers"]
    assert content.answers.allergies == []  # "said none" survives the round trip


def test_a_draft_without_an_overview_reads_as_none():
    assert SummaryContent.from_stored(summary_draft(overview=None)).overview is None


@pytest.mark.parametrize("words", ["unknown", "not specified", "none", "n/a"])
def test_the_doctors_words_are_kept_even_when_a_model_would_call_them_filler(words):
    assert ReviewedAnswers(family_history=words).family_history == words


def test_a_too_long_text_is_refused_not_cut():
    with pytest.raises(ValidationError):
        ReviewedAnswers(onset="x" * (MAX_DOCTOR_TEXT_CHARACTERS + 1))


def test_blank_fields_count_as_not_given_and_blank_rows_are_ignored():
    answers = ReviewedAnswers(onset="  ", allergies=["", "penicillin", "  "])
    assert answers.onset is None
    assert answers.allergies == ["penicillin"]


def test_too_many_list_items_are_refused():
    with pytest.raises(ValidationError):
        ReviewedAnswers(past_history=["item"] * (MAX_DOCTOR_LIST_ITEMS + 1))


@pytest.mark.parametrize("severity", [-1, 11, "7/10"])
def test_severity_must_be_a_whole_number_from_0_to_10(severity):
    with pytest.raises(ValidationError):
        ReviewedAnswers(severity=severity)


def test_unknown_answer_fields_are_refused():
    with pytest.raises(ValidationError):
        ReviewedAnswers(diagnosis="anything")


def test_the_doctor_can_confirm_a_close_medicine_match():
    medicine = ReviewedMedicine(as_said="Panadol CF", generic="paracetamol", match="confirmed")
    assert medicine.match == "confirmed"


@pytest.mark.parametrize(
    ("medicine", "message"),
    [
        ({"as_said": "Panadol", "match": "confirmed"}, GENERIC_NEEDED_MESSAGE),
        ({"as_said": "Drops", "generic": "something", "match": "not_recognised"}, NO_GENERIC_MESSAGE),
    ],
)
def test_a_generic_name_must_fit_the_match(medicine, message):
    with pytest.raises(ValidationError, match=message):
        ReviewedMedicine(**medicine)


def test_an_edit_cannot_carry_facts_written_by_code():
    for fact in ("flags", "end_reason", "language", "unanswered"):
        with pytest.raises(ValidationError):
            SummaryEdit.model_validate({"revision": 1, "answers": {}, fact: "anything"})


def test_an_edit_needs_a_real_revision():
    with pytest.raises(ValidationError):
        SummaryEdit(revision=0, answers=ReviewedAnswers())
