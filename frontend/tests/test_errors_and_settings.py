"""Calm error messages, and the app's settings."""

import pytest
from pydantic import ValidationError

from ui.api import ApiError, FieldProblem
from ui.errors import friendly_message, location_name, wait_text
from ui.settings import Settings


def test_backend_message_is_shown_as_sent():
    assert friendly_message(ApiError(409, "conflict", "That time is already booked.")) == "That time is already booked."


def test_one_field_problem_is_one_line():
    error = ApiError(422, "validation_error", "x", fields=(FieldProblem("body.phone", "Value error, Please enter a valid phone number."),))
    assert friendly_message(error) == "Phone: Please enter a valid phone number."


def test_several_field_problems_become_a_list():
    fields = (FieldProblem("body.full_name", "Field required"), FieldProblem("body.date_of_birth", "Field required"))
    message = friendly_message(ApiError(422, "validation_error", "x", fields=fields))
    assert message.splitlines() == ["Please check these fields:", "- Full name: This is required.", "- Date of birth: This is required."]


def test_nested_location_names_rows():
    assert location_name("body.answers.medicines.0.generic") == "Medicines, row 1, Generic name"


def test_too_many_requests_says_how_long_to_wait():
    message = friendly_message(ApiError(429, "too_many_requests", "Too many attempts.", retry_after=600))
    assert message == "Too many attempts. You can try again in about 10 minutes."


@pytest.mark.parametrize(("seconds", "words"), [(0, "about 1 second"), (45, "about 45 seconds"), (60, "about 1 minute"), (61, "about 2 minutes")])
def test_wait_text(seconds, words):
    assert wait_text(seconds) == words


def test_backend_url_loses_trailing_slash():
    assert Settings(backend_url="https://api.example.com/").backend_url == "https://api.example.com"


@pytest.mark.parametrize("values", [{"backend_url": "backend:8000"}, {"fallback_timezone": "Asia/Nowhere"}, {"emergency_number": "call 1122"}])
def test_bad_settings_are_refused(values):
    with pytest.raises(ValidationError):
        Settings(**{"backend_url": "http://backend:8000", **values})
