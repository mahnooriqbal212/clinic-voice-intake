"""Reading and editing a doctor's summary: values as words, and the edit body the backend expects.

The doctor's edit is sent whole (revision, overview, every answer field), exactly as the backend's SummaryEdit
model asks. Empty boxes mean "not given". For a list (symptoms, allergies, medicines...) an empty box means
"none" when the summary already held a list, so a patient's "no allergies" is kept, and "not given" otherwise.
"""

from typing import Any

from ui.labels import (
    ANSWER_FIELDS,
    LIST_ANSWER_FIELDS,
    MATCH_LABELS,
    MEDICINES_FIELD,
    OVERVIEW_FIELD,
    SEVERITY_FIELD,
    MatchKind,
    label_for,
)

MEDICINE_KEYS: tuple[str, ...] = ("as_said", "generic", "match", "dose", "how_often")
NOT_GIVEN = "Not given"
NONE_REPORTED = "None reported"


# --- values as words ---


def describe_medicine(medicine: dict[str, Any]) -> str:
    """One medicine on one line: "Panadol → paracetamol (Known name), 500 mg, twice a day"."""
    name = medicine.get("as_said") or ""
    generic = medicine.get("generic")
    words = f"{name} → {generic}" if generic else name
    words += f" ({label_for(MATCH_LABELS, medicine.get('match'))})"
    details = [value for value in (medicine.get("dose"), medicine.get("how_often")) if value]
    return ", ".join([words, *details])


def describe_value(field: str, value: Any) -> str:
    """Any summary value as text a doctor reads at a glance."""
    if value is None:
        return NOT_GIVEN
    if field == MEDICINES_FIELD:
        return "\n".join(f"- {describe_medicine(item)}" for item in value) if value else NONE_REPORTED
    if isinstance(value, list):
        return "\n".join(f"- {item}" for item in value) if value else NONE_REPORTED
    if field == SEVERITY_FIELD:
        return f"{value} out of 10"
    return str(value)


def field_value(content: dict[str, Any], field: str) -> Any:
    """A field of a summary: the overview, or one answer."""
    if field == OVERVIEW_FIELD:
        return content.get(OVERVIEW_FIELD)
    return (content.get("answers") or {}).get(field)


def close_matches(summary: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    """Medicines whose generic name the doctor should confirm, with their position in the list."""
    medicines = field_value(summary, MEDICINES_FIELD) or []
    return [(index, item) for index, item in enumerate(medicines) if item.get("match") == MatchKind.CLOSE]


# --- form values ---


def to_box_text(value: Any) -> str:
    """A text value for an input box ("" when not given)."""
    return "" if value is None else str(value)


def to_lines(values: list[str] | None) -> str:
    """A list as one item per line."""
    return "\n".join(values or [])


def from_box_text(text: str | None) -> str | None:
    """An input box's text, or None when it was left empty."""
    text = (text or "").strip()
    return text or None


def empty_list_value(original: Any) -> list | None:
    """What an emptied list box means: "none" when the summary held a list, "not given" otherwise."""
    return [] if isinstance(original, list) else None


def from_lines(text: str | None, original: Any) -> list[str] | None:
    """A one-item-per-line box as a list. Empty lines are ignored."""
    items = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return items or empty_list_value(original)


def medicine_rows(medicines: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """Medicines as table rows (empty cells instead of None)."""
    return [{key: to_box_text(item.get(key)) for key in MEDICINE_KEYS} for item in medicines or []]


def cell_text(value: Any) -> str | None:
    """A table cell as text, or None for an empty cell (the table gives None or NaN for new rows)."""
    if value is None or (isinstance(value, float) and value != value):  # NaN is the only value unequal to itself
        return None
    return from_box_text(str(value))


def row_to_medicine(row: dict[str, Any]) -> dict[str, Any] | None:
    """One table row as a medicine, or None for a fully empty row. A new row without a match counts as checked by
    the doctor when it has a generic name, and as not recognised when it has none."""
    medicine = {key: cell_text(row.get(key)) for key in MEDICINE_KEYS}
    if not any(medicine.values()):
        return None
    if medicine["match"] is None:
        medicine["match"] = MatchKind.CONFIRMED if medicine["generic"] else MatchKind.NOT_RECOGNISED
    return medicine


def rows_to_medicines(rows: list[dict[str, Any]], original: Any) -> list[dict[str, Any]] | None:
    medicines = [medicine for medicine in map(row_to_medicine, rows) if medicine is not None]
    return medicines or empty_list_value(original)


# --- edit bodies ---


def answers_of(summary: dict[str, Any]) -> dict[str, Any]:
    """Every editable answer field of a summary (the backend refuses unknown fields)."""
    answers = summary.get("answers") or {}
    return {field: answers.get(field) for field in ANSWER_FIELDS}


def edit_from_summary(summary: dict[str, Any]) -> dict[str, Any]:
    """An edit body that keeps the summary exactly as it is (a starting point for one small change)."""
    answers = answers_of(summary)
    medicines = answers[MEDICINES_FIELD]
    if medicines is not None:
        answers[MEDICINES_FIELD] = [{key: item.get(key) for key in MEDICINE_KEYS} for item in medicines]
    return {"revision": summary["revision"], "overview": summary.get(OVERVIEW_FIELD), "answers": answers}


def confirm_medicine_edit(summary: dict[str, Any], index: int) -> dict[str, Any]:
    """An edit body that marks one close medicine match as checked by the doctor."""
    edit = edit_from_summary(summary)
    medicines = edit["answers"][MEDICINES_FIELD]
    medicines[index] = {**medicines[index], "match": MatchKind.CONFIRMED.value}
    return edit


def edit_from_form(summary: dict[str, Any], overview: str, boxes: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The edit body from the form: boxes holds each answer field's box value, rows the medicine table."""
    original = answers_of(summary)
    answers: dict[str, Any] = {}
    for field in ANSWER_FIELDS:
        if field == MEDICINES_FIELD:
            answers[field] = rows_to_medicines(rows, original[field])
        elif field == SEVERITY_FIELD:
            answers[field] = boxes.get(field)
        elif field in LIST_ANSWER_FIELDS:
            answers[field] = from_lines(boxes.get(field), original[field])
        else:
            answers[field] = from_box_text(boxes.get(field))
    return {"revision": summary["revision"], "overview": from_box_text(overview), "answers": answers}
