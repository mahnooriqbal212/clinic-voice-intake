"""Patient models used by reception: register, search, open and correct a patient.

Only identity details live here (name, phone, date of birth). Nothing medical is ever part of these models.
"""

import re
import uuid
from datetime import date, datetime
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.db.base import NAME_MAX_LENGTH
from app.schemas.common import PersonName

# Digits, spaces, dashes and brackets, with an optional leading +; it must start and end with a digit
PHONE_PATTERN = re.compile(r"\+?[0-9][0-9 ()-]*[0-9]")
PHONE_MIN_DIGITS = 7
PHONE_MAX_DIGITS = 15  # the international maximum (E.164)
PHONE_MAX_LENGTH = 25
INVALID_PHONE_MESSAGE = "Please enter a valid phone number."

EARLIEST_BIRTH_DATE = date(1900, 1, 1)
INVALID_BIRTH_DATE_MESSAGE = "Please enter a real date of birth (not in the future)."

DEFAULT_PATIENT_PAGE_SIZE = 20
MAX_PATIENT_PAGE_SIZE = 100

NOTHING_TO_CHANGE_MESSAGE = "Please change at least one field."
EMPTY_FIELD_MESSAGE = "Name, phone and date of birth cannot be emptied."


def check_phone(phone: str) -> str:
    """Return the phone as typed (spaces around it removed), or refuse one that cannot be a phone number."""
    digit_count = sum(character.isdigit() for character in phone)
    if not PHONE_PATTERN.fullmatch(phone) or not PHONE_MIN_DIGITS <= digit_count <= PHONE_MAX_DIGITS:
        raise ValueError(INVALID_PHONE_MESSAGE)
    return phone


def check_birth_date(value: date) -> date:
    """Refuse a date of birth in the future or before EARLIEST_BIRTH_DATE (almost always a typo)."""
    if not EARLIEST_BIRTH_DATE <= value <= date.today():
        raise ValueError(INVALID_BIRTH_DATE_MESSAGE)
    return value


PhoneNumber = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=PHONE_MIN_DIGITS, max_length=PHONE_MAX_LENGTH),
    AfterValidator(check_phone),
]
BirthDate = Annotated[date, AfterValidator(check_birth_date)]
# Part of a name, matched anywhere in full_name, ignoring upper/lower case
NameSearch = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX_LENGTH)]


class NewPatientRequest(BaseModel):
    """What reception sends to register a patient."""

    full_name: PersonName
    phone: PhoneNumber
    date_of_birth: BirthDate


class PatientChanges(BaseModel):
    """A correction to a patient's details. Send only the fields that change."""

    full_name: PersonName | None = None
    phone: PhoneNumber | None = None
    date_of_birth: BirthDate | None = None

    @model_validator(mode="after")
    def check_something_changes(self) -> "PatientChanges":
        """Refuse an empty correction, and refuse sending null for a required detail."""
        sent = self.model_dump(exclude_unset=True)
        if not sent:
            raise ValueError(NOTHING_TO_CHANGE_MESSAGE)
        if None in sent.values():
            raise ValueError(EMPTY_FIELD_MESSAGE)
        return self

    def sent_fields(self) -> dict[str, Any]:
        """Only the fields the caller actually sent."""
        return self.model_dump(exclude_unset=True)


class PatientView(BaseModel):
    """A patient as reception sees them."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    phone: str
    date_of_birth: date
    created_at: datetime


class PatientListQuery(BaseModel):
    """Search and paging for the patient list."""

    model_config = ConfigDict(extra="forbid")

    search: NameSearch | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=DEFAULT_PATIENT_PAGE_SIZE, ge=1, le=MAX_PATIENT_PAGE_SIZE)


class PatientPage(BaseModel):
    """One page of patients. next_offset is empty on the last page."""

    items: list[PatientView]
    next_offset: int | None
