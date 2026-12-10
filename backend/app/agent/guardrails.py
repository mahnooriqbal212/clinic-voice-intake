"""Code guardrail on what the assistant writes: a last screen for diagnosis, treatment, dose or reassurance.

The prompts already forbid advice; this screen catches a model that slips anyway. It checks the assistant's
own text only (never the patient's), costs nothing and cannot be talked out of its rules. When it fires,
the caller uses a fixed, reviewed text instead. A harmless sentence blocked now and then only means a fixed
question is asked instead.
"""

import re

ENGLISH_PATTERNS = (
    r"\bdiagnos",
    r"\bprescrib",  # prescribe, prescribing (not "prescription", which a question may mention)
    r"\b(?:you|it|this) (?:probably|likely|may|might|could|must) (?:have|be)\b",
    r"\b(?:sounds|seems|looks) like\b",
    r"\bi (?:recommend|suggest|advise)\b",
    r"\bmy advice\b",
    r"\b(?:you should|you must|you need to|please|try to) (?:take|use|start|stop|try|drink|apply|rest|avoid)\b",
    r"\bdon'?t worry\b",
    r"\b(?:not|nothing) (?:serious|to worry)\b",
)
DOSE_PATTERN = re.compile(r"\b\d+(?:\.\d+)? ?(?:mg|mcg|ml)\b", re.IGNORECASE)
ROMAN_URDU_PATTERNS = (
    r"\btashkhees\b",
    r"\bnuskh[ae] (?:likh|de)",
    r"\b(?:dawa|dawai|goli|tablet) (?:le lein|lein|khayen|kha lein|istemal karein)\b",
    r"\b(?:kha lein|pi lein|istemal karein|aaram karein)\b",
    r"\b(?:fikar|fikr|pareshan) (?:na|mat) (?:karein|karen|hon|ho)\b",
    r"\bshayad aap ko\b",
    r"\bsanjeeda (?:baat )?nahi\b",
)
URDU_PHRASES = (
    "تشخیص",
    "نسخہ لکھ",
    "شاید آپ کو",
    "پریشان نہ",
    "فکر نہ",
    "فکر مت",
    "سنجیدہ نہیں",
    "دوا لیں",
    "دوا کھائیں",
    "گولی لیں",
    "کھا لیں",
    "استعمال کریں",
)
ADVICE_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (*ENGLISH_PATTERNS, *ROMAN_URDU_PATTERNS, *(re.escape(phrase) for phrase in URDU_PHRASES))
)


def looks_like_advice(text: str, allow_doses: bool = False) -> bool:
    """True when the assistant's text seems to diagnose, treat, give a dose, or reassure.

    allow_doses skips only the dose check. The doctor's summary uses it, because it reports the dose the
    patient said they take ("Panadol 500 mg twice a day"); every other check still applies there.
    Text shown to the patient always keeps the dose check.
    """
    if not allow_doses and DOSE_PATTERN.search(text):
        return True
    return any(pattern.search(text) for pattern in ADVICE_PATTERNS)
