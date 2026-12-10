"""The doctor's edit body and summary values as words."""

import math

from ui.labels import ANSWER_FIELDS
from ui.summaries import (
    confirm_medicine_edit,
    describe_value,
    edit_from_form,
    edit_from_summary,
    from_lines,
    rows_to_medicines,
)

SUMMARY = {
    "revision": 3,
    "overview": "Headache for two days.",
    "answers": {
        "chief_complaint": "headache",
        "severity": 6,
        "allergies": [],
        "associated_symptoms": ["nausea"],
        "medicines": [{"as_said": "Panadol CF", "generic": "paracetamol", "match": "close", "dose": None, "how_often": None}],
    },
}


def test_list_box_keeps_none_reported_when_emptied():
    assert from_lines("", []) == []
    assert from_lines("  \n ", ["nausea"]) == []


def test_list_box_is_not_given_when_it_never_held_a_list():
    assert from_lines("", None) is None


def test_list_box_ignores_empty_lines():
    assert from_lines("nausea\n\n  light hurts  \n", None) == ["nausea", "light hurts"]


def test_medicine_rows_drop_empty_rows_and_nan_cells():
    rows = [
        {"as_said": "Brufen", "generic": "ibuprofen", "match": "exact", "dose": float("nan"), "how_often": None},
        {"as_said": None, "generic": "", "match": None, "dose": math.nan, "how_often": None},
    ]
    assert rows_to_medicines(rows, None) == [
        {"as_said": "Brufen", "generic": "ibuprofen", "match": "exact", "dose": None, "how_often": None}
    ]


def test_new_medicine_row_gets_a_fitting_match():
    added = rows_to_medicines([{"as_said": "Flagyl", "generic": "metronidazole"}, {"as_said": "kuch dawa"}], None)
    assert [medicine["match"] for medicine in added] == ["confirmed", "not_recognised"]


def test_form_edit_sends_every_answer_field_and_the_revision():
    boxes = {field: "" for field in ANSWER_FIELDS}
    boxes.update({"chief_complaint": "  headache  ", "severity": 7, "allergies": "", "associated_symptoms": "nausea"})
    edit = edit_from_form(SUMMARY, "  ", boxes, rows=[])
    assert edit["revision"] == 3
    assert edit["overview"] is None
    assert set(edit["answers"]) == set(ANSWER_FIELDS)
    assert edit["answers"]["chief_complaint"] == "headache"
    assert edit["answers"]["severity"] == 7
    assert edit["answers"]["allergies"] == []  # the patient's "no allergies" survives an empty box
    assert edit["answers"]["onset"] is None
    assert edit["answers"]["medicines"] == []  # the summary held medicines; an emptied table means none


def test_confirming_a_close_medicine_changes_only_its_match():
    edit = confirm_medicine_edit(SUMMARY, 0)
    assert edit["answers"]["medicines"][0]["match"] == "confirmed"
    assert edit["answers"]["medicines"][0]["generic"] == "paracetamol"
    assert SUMMARY["answers"]["medicines"][0]["match"] == "close"  # the kept summary is not changed in place
    assert edit_from_summary(SUMMARY)["answers"]["chief_complaint"] == "headache"


def test_values_as_words():
    assert describe_value("onset", None) == "Not given"
    assert describe_value("allergies", []) == "None reported"
    assert describe_value("severity", 6) == "6 out of 10"
    assert describe_value("medicines", SUMMARY["answers"]["medicines"]) == "- Panadol CF → paracetamol (Please confirm)"
