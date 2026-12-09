"""Patient endpoints. A patient has no account: every endpoint here is opened by the link token alone.

The token check sits on the router itself, so no endpoint in this file can forget it. A patient reaches only
the intake their own link opens; there is no id in any address here to try someone else's.
"""

from http import HTTPStatus

from fastapi import APIRouter, Depends

from app.db.session import DbSession
from app.schemas.intake import ConsentRequest, PatientSession
from app.security.patient_access import ConsentedIntake, PatientIntakeDep, get_patient_intake
from app.services.patient_intake import build_session, give_consent, withdraw_consent

router = APIRouter(prefix="/patient", tags=["patient"], dependencies=[Depends(get_patient_intake)])


@router.get("/session")
async def read_my_session(patient: PatientIntakeDep) -> PatientSession:
    """My intake: its status, whether consent is still needed, my visit time and doctor, and the consent text."""
    return build_session(patient)


@router.post("/consent")
async def accept_consent(body: ConsentRequest, patient: PatientIntakeDep, db: DbSession) -> PatientSession:
    """Accept the consent text I was shown (by its version) and choose my language. The intake starts."""
    await give_consent(db, patient.intake, body)
    await db.commit()
    return build_session(patient)


@router.post("/withdraw", status_code=HTTPStatus.NO_CONTENT)
async def withdraw_my_consent(patient: ConsentedIntake, db: DbSession) -> None:
    """Take back my consent. My answers are removed and my link stops working."""
    await withdraw_consent(db, patient.intake)
    await db.commit()
