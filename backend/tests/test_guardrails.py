"""Tests for the advice guard on the assistant's own text."""

import pytest

from app.agent.guardrails import DOSE_PATTERN, looks_like_advice
from app.agent.texts import FIXED_TEXTS, TEMPLATE_QUESTIONS

ADVICE = [
    "It sounds like you have a migraine.",
    "You probably have an infection.",
    "This could be your blood pressure.",
    "I recommend resting for two days.",
    "You should take Panadol for the pain.",
    "Please drink more water.",
    "Take 500 mg twice a day.",
    "Don't worry, it is nothing serious.",
    "Your doctor will diagnose it, but it may be a cold.",
    "I will prescribe something.",
    "Shayad aap ko migraine hai.",
    "Panadol ki goli kha lein.",
    "Pareshan na hon, yeh sanjeeda nahi hai.",
    "Dawa istemal karein.",
    "شاید آپ کو مائیگرین ہے۔",
    "پریشان نہ ہوں۔",
    "یہ دوا لیں۔",
]
SAFE_QUESTIONS = [
    "Do you have a fever?",
    "Are you taking any medicines at the moment?",
    "How many tablets of it do you take in a day?",
    "Have you had any infections in the past?",
    "Does the pain get worse when you move?",
    "Kya aap koi dawa le rahe hain?",
    "Dard kab shuru hua?",
    "کیا آپ کو بخار ہے؟",
    "کیا آپ کوئی دوا لے رہے ہیں؟",
]


@pytest.mark.parametrize("text", ADVICE)
def test_advice_is_caught(text):
    assert looks_like_advice(text)


REPORTED_DOSE = "The patient says they take Panadol 500 mg twice a day and are allergic to penicillin."


def test_a_dose_is_caught_in_text_for_the_patient():
    assert looks_like_advice(REPORTED_DOSE)


def test_a_summary_may_report_the_dose_the_patient_said():
    assert not looks_like_advice(REPORTED_DOSE, allow_doses=True)


@pytest.mark.parametrize("text", [text for text in ADVICE if not DOSE_PATTERN.search(text)])
def test_every_other_advice_check_still_applies_to_a_summary(text):
    assert looks_like_advice(text, allow_doses=True)


@pytest.mark.parametrize("text", SAFE_QUESTIONS)
def test_ordinary_questions_pass(text):
    assert not looks_like_advice(text)


def test_every_fixed_question_passes_the_guard():
    texts = [text for questions in TEMPLATE_QUESTIONS.values() for text in questions.values()]
    assert [text for text in texts if looks_like_advice(text)] == []


def test_every_fixed_message_passes_the_guard():
    texts = [text for messages in FIXED_TEXTS.values() for text in messages.values()]
    assert [text for text in texts if looks_like_advice(text)] == []
