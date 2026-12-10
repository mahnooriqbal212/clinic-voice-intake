"""Models for the patient's conversation with the intake assistant.

The patient sees their own messages and the assistant's, nothing else: never the structured notes, the
emergency check results or the doctor's summary.
"""

from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

from app.agent.prompts import MAX_ANSWER_CHARACTERS
from app.agent.schemas import MessageSource, Speaker
from app.db.models import IntakeStatus


class ChatMessage(BaseModel):
    """One message as the patient's screen shows it."""

    role: Speaker
    text: str
    at: AwareDatetime


class ConversationView(BaseModel):
    status: IntakeStatus
    messages: list[ChatMessage]


class PatientMessage(BaseModel):
    """One answer from the patient. A spoken answer is sent as the text the patient checked, with source "voice"."""

    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_ANSWER_CHARACTERS)]
    source: MessageSource = MessageSource.TYPED  # reported by the patient's app; used for notes, never for access


class SpokenAnswer(BaseModel):
    """The words heard in a recording, for the patient to check or correct before sending them."""

    text: str


class TurnReply(BaseModel):
    """The assistant's new messages after one patient message or the Finish button."""

    status: IntakeStatus
    replies: list[ChatMessage]
    finished: bool  # True: the intake is complete and the link stops working
    show_emergency_help: bool  # True: this answer may describe an emergency (the page can show help clearly)
