"""Patient endpoints. A patient has no account: every endpoint here is opened by the link token alone.

The token check sits on the router itself, so no endpoint in this file can forget it. A patient reaches only
the intake their own link opens; there is no id in any address here to try someone else's.
"""

from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends

from app.agent.graph import AgentTools
from app.db.redis import RedisClient
from app.db.session import DbSession
from app.schemas.conversation import ConversationView, PatientMessage, TurnReply
from app.schemas.intake import ConsentRequest, PatientSession
from app.security.patient_access import ConsentedIntake, PatientIntake, PatientIntakeDep, get_patient_intake
from app.services.conversation import count_message, default_agent_tools, read_conversation, take_turn
from app.services.patient_intake import build_session, give_consent, withdraw_consent

router = APIRouter(prefix="/patient", tags=["patient"], dependencies=[Depends(get_patient_intake)])


def get_agent_tools(redis: RedisClient) -> AgentTools:
    """The agent's models and guideline search (tests replace this dependency with scripted fakes)."""
    return default_agent_tools(redis)


async def get_messaging_intake(patient: ConsentedIntake, redis: RedisClient) -> PatientIntake:
    """The patient's consented intake, counting one message toward its message limit."""
    await count_message(redis, patient.intake)
    return patient


AgentToolsDep = Annotated[AgentTools, Depends(get_agent_tools)]
MessagingIntake = Annotated[PatientIntake, Depends(get_messaging_intake)]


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


@router.get("/conversation")
async def read_my_conversation(patient: ConsentedIntake) -> ConversationView:
    """My conversation with the assistant so far."""
    return read_conversation(patient.intake)


@router.post("/messages")
async def send_message(
    body: PatientMessage, patient: MessagingIntake, db: DbSession, redis: RedisClient, tools: AgentToolsDep
) -> TurnReply:
    """Send one answer. The reply holds the assistant's new messages: usually one question, plus a fixed
    safety message when needed, or the closing message when the intake is complete."""
    return await take_turn(db, redis, patient, body.text, tools)


@router.post("/finish")
async def finish_intake(patient: MessagingIntake, db: DbSession, redis: RedisClient, tools: AgentToolsDep) -> TurnReply:
    """Finish now. My answers so far go to my doctor and my link stops working."""
    return await take_turn(db, redis, patient, None, tools)
