"""Turn an ApiError into one calm sentence for staff screens.

The backend already writes user-facing messages, so most errors are shown as sent. Two need more words: a
validation reply lists each field with its problem, and a "too many requests" reply says how long to wait.
"""

from ui.api import ApiError, FieldProblem
from ui.labels import FORM_FIELD_LABELS, readable

TOO_MANY_REQUESTS = "too_many_requests"
VALIDATION_ERROR = "validation_error"
LOCATION_PREFIXES = frozenset({"body", "query", "path"})
HIDDEN_LOCATION_PARTS = frozenset({"answers"})  # a wrapper in the doctor's edit body, not a field to name
VALUE_ERROR_PREFIX = "Value error, "
SECONDS_PER_MINUTE = 60

PROBLEM_WORDS: dict[str, str] = {
    "Field required": "This is required.",
    "Input should be a valid date": "Please enter a valid date.",
    "Input should be a valid UUID": "Please choose from the list.",
}


def wait_text(seconds: int) -> str:
    """How long to wait, in words a person reads easily."""
    if seconds <= 1:
        return "about 1 second"
    if seconds < SECONDS_PER_MINUTE:
        return f"about {seconds} seconds"
    minutes = -(-seconds // SECONDS_PER_MINUTE)  # round up
    return "about 1 minute" if minutes == 1 else f"about {minutes} minutes"


def location_name(field: str) -> str:
    """A backend field location ("body.answers.medicines.0.generic") as words ("Medicines, row 1, Generic name")."""
    parts = field.split(".")
    if parts and parts[0] in LOCATION_PREFIXES:
        parts = parts[1:]
    words = []
    for part in parts:
        if part in HIDDEN_LOCATION_PARTS:
            continue
        words.append(f"row {int(part) + 1}" if part.isdigit() else FORM_FIELD_LABELS.get(part, readable(part)))
    return ", ".join(words) or "This form"


def problem_words(problem: str) -> str:
    """A validation problem without Pydantic's technical prefix."""
    problem = problem.removeprefix(VALUE_ERROR_PREFIX)
    return PROBLEM_WORDS.get(problem, problem)


def describe_field_problem(item: FieldProblem) -> str:
    return f"{location_name(item.field)}: {problem_words(item.problem)}"


def friendly_message(error: ApiError) -> str:
    """The message to show for a failed call. Lines start with "- " when several fields have problems."""
    if error.code == VALIDATION_ERROR and error.fields:
        lines = [describe_field_problem(item) for item in error.fields]
        if len(lines) == 1:
            return lines[0]
        return "Please check these fields:\n" + "\n".join(f"- {line}" for line in lines)
    if error.code == TOO_MANY_REQUESTS and error.retry_after:
        return f"{error.message} You can try again in {wait_text(error.retry_after)}."
    return error.message
