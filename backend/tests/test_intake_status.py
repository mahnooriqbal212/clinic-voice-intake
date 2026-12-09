"""The effective intake status: an open intake whose link time has passed shows as expired.

The same rule exists twice (Python for a loaded row, SQL for queries), so every case checks both agree.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.db.models import IntakeSession, IntakeStatus
from tests.db_rows import add_intake, add_visit

pytestmark = pytest.mark.anyio

FUTURE = timedelta(hours=1)
PAST = timedelta(hours=-1)

CASES = [
    (IntakeStatus.PENDING, FUTURE, IntakeStatus.PENDING),
    (IntakeStatus.PENDING, PAST, IntakeStatus.EXPIRED),
    (IntakeStatus.IN_PROGRESS, FUTURE, IntakeStatus.IN_PROGRESS),
    (IntakeStatus.IN_PROGRESS, PAST, IntakeStatus.EXPIRED),
    (IntakeStatus.COMPLETED, PAST, IntakeStatus.COMPLETED),  # a finished intake stays finished
    (IntakeStatus.WITHDRAWN, PAST, IntakeStatus.WITHDRAWN),
    (IntakeStatus.EXPIRED, FUTURE, IntakeStatus.EXPIRED),
]


async def intake_with(db, status: IntakeStatus, expires_in: timedelta) -> IntakeSession:
    _, _, appointment = await add_visit(db)
    intake = await add_intake(db, appointment, expires_in=expires_in)
    now = datetime.now(UTC)
    if status not in (IntakeStatus.PENDING, IntakeStatus.EXPIRED):
        intake.consent_given_at, intake.consent_version = now, "v1"
    if status is IntakeStatus.COMPLETED:
        intake.completed_at = now
    intake.status = status
    await db.flush()
    return intake


@pytest.mark.parametrize(("stored", "expires_in", "expected"), CASES, ids=lambda value: str(value))
async def test_effective_status_in_python_and_sql(db, stored, expires_in, expected):
    intake = await intake_with(db, stored, expires_in)

    in_sql = await db.scalar(select(IntakeSession.effective_status).where(IntakeSession.id == intake.id))

    assert intake.effective_status is expected
    assert in_sql is expected
