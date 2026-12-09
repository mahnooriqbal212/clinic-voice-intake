"""Field types used by several request models."""

from typing import Annotated

from pydantic import StringConstraints

from app.db.base import NAME_MAX_LENGTH

# A person's name: surrounding spaces removed, never empty, fits the database column
PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX_LENGTH)]
