"""The patient's conversation with the intake assistant: show it, take one turn, finish it.

One turn = load the encrypted transcript and notes, run the agent graph once, save the result.
Model calls take seconds, so no database transaction or row lock is held while they run: the read
transaction ends first, and the intake row is locked again only to save. A short Redis lock stops two
messages of the same intake from running at the same time.

Redis keys (each one expires by itself):
  patient:turn-lock:<intake id>  value: a random owner code. Set with NX ("only if nobody holds it") and a TTL of
                                 120 seconds, like a "room in use" sign that falls off by itself if someone forgets
                                 it. Removed at the end of the turn, but only by the turn that put it there.
  patient:messages:<intake id>   messages sent for one intake in the current window (30 per 15 minutes), on top
                                 of the general 300-request limit, because each message costs model calls.
"""

import logging
import secrets
from datetime import UTC, datetime

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.graph import AgentTools, TurnState, run_turn
from app.agent.retriever import retrieve_guidelines
from app.agent.schemas import (
    MessageSource,
    SafetyResult,
    TranscriptTurn,
    dump_state,
    dump_transcript,
    read_state,
    read_transcript,
)
from app.agent.summary import DraftedSummary
from app.agent.tracing import private_values, traced_run, tracing_enabled
from app.config import get_settings
from app.db.models import ActorRole, AuditAction, IntakeLanguage, IntakeSession, IntakeStatus, Patient, Summary
from app.errors import IntakeLinkError, TurnInProgressError
from app.schemas.conversation import ChatMessage, ConversationView, TurnReply
from app.security.patient_access import PatientIntake, window_seconds
from app.security.rate_limit import RateLimit, enforce_limit
from app.services.audit import record_audit
from app.services.intake_links import INTAKE_TARGET
from app.services.patient_intake import audit_patient_action, lock_intake

logger = logging.getLogger(__name__)

TURN_LOCK_PREFIX = "patient:turn-lock"
TURN_LOCK_SECONDS = 120  # longer than the slowest possible turn (every model call timing out and retried once)
MESSAGES_PREFIX = "patient:messages"
OWNER_CODE_BYTES = 16
# Delete the lock only if it still holds our owner code (one atomic step inside Redis), so a turn that ran past
# the TTL can never remove the lock of the next turn
RELEASE_LOCK_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""
NEEDS_HELP = frozenset({SafetyResult.EMERGENCY, SafetyResult.FAILED})
SAFETY_AUDIT_ACTIONS = {
    SafetyResult.EMERGENCY: AuditAction.EMERGENCY_DETECTED,
    SafetyResult.FAILED: AuditAction.SAFETY_CHECK_FAILED,
}


# --- limits and the turn lock ---


def messages_key(intake: IntakeSession) -> str:
    return f"{MESSAGES_PREFIX}:{intake.id}"


def message_limit() -> RateLimit:
    return RateLimit(max_hits=get_settings().patient_max_messages, window_seconds=window_seconds())


async def count_message(redis: Redis, intake: IntakeSession) -> None:
    """Count one message or Finish for the intake (429 with Retry-After once over the limit)."""
    await enforce_limit(redis, messages_key(intake), message_limit())


def turn_lock_key(intake: IntakeSession) -> str:
    return f"{TURN_LOCK_PREFIX}:{intake.id}"


async def acquire_turn_lock(redis: Redis, intake: IntakeSession) -> str:
    """Take the intake's turn lock and return the owner code. 409 if another turn is running."""
    owner = secrets.token_hex(OWNER_CODE_BYTES)
    if not await redis.set(turn_lock_key(intake), owner, nx=True, ex=TURN_LOCK_SECONDS):
        raise TurnInProgressError()
    return owner


async def release_turn_lock(redis: Redis, intake: IntakeSession, owner: str) -> None:
    """Remove our own lock. If Redis fails here the turn is already saved, so only log: the lock expires anyway."""
    try:
        await redis.eval(RELEASE_LOCK_SCRIPT, 1, turn_lock_key(intake), owner)
    except RedisError as error:
        logger.warning("Could not release a turn lock (%s); it expires by itself", type(error).__name__)


# --- reading ---


def intake_language(intake: IntakeSession) -> IntakeLanguage:
    return IntakeLanguage(intake.language) if intake.language else IntakeLanguage.ENGLISH


def to_chat_messages(turns: list[TranscriptTurn]) -> list[ChatMessage]:
    """Turns as the patient sees them: who, what and when (never the safety check result)."""
    return [ChatMessage(role=turn.role, text=turn.text, at=turn.at) for turn in turns]


def read_conversation(intake: IntakeSession) -> ConversationView:
    return ConversationView(status=intake.effective_status, messages=to_chat_messages(read_transcript(intake.transcript)))


# --- one turn ---


def default_agent_tools(redis: Redis) -> AgentTools:
    """The real tools: configured models and the guideline retriever with its Redis cache."""

    async def search(topic: str):
        return await retrieve_guidelines(topic, redis)

    return AgentTools(search=search, max_patient_turns=get_settings().intake_max_patient_turns)


async def trace_redaction_values(db: AsyncSession, patient: PatientIntake) -> list[str]:
    """This patient's details to remove from traces. Loaded only when tracing is on (otherwise no query)."""
    if not tracing_enabled(get_settings()):
        return []
    row = await db.get(Patient, patient.appointment.patient_id)
    return private_values(row.full_name, row.phone, row.date_of_birth) if row else []


def build_turn_input(
    intake: IntakeSession, answer: str | None, now: datetime, source: MessageSource = MessageSource.TYPED
) -> TurnState:
    return {
        "language": intake_language(intake),
        "now": now,
        "answer": answer,
        "source": source,
        "transcript": read_transcript(intake.transcript),
        "saved": read_state(intake.agent_state),
        "replies": [],
    }


def ensure_still_open(intake: IntakeSession) -> None:
    """The patient may have withdrawn while the models were working: then nothing is saved."""
    if intake.status is not IntakeStatus.IN_PROGRESS:
        raise IntakeLinkError()


def record_safety(db: AsyncSession, intake: IntakeSession, safety: SafetyResult | None, now: datetime) -> None:
    """Remember the first emergency time (readable, no text) and audit every flagged or unchecked answer."""
    if safety is SafetyResult.EMERGENCY and intake.emergency_detected_at is None:
        intake.emergency_detected_at = now
    if safety in SAFETY_AUDIT_ACTIONS:
        record_audit(db, SAFETY_AUDIT_ACTIONS[safety], ActorRole.SYSTEM, target_type=INTAKE_TARGET, target_id=intake.id)


def complete_intake(db: AsyncSession, intake: IntakeSession, summary: DraftedSummary, now: datetime) -> None:
    """Close the intake and store the doctor's draft (the AI version is kept unchanged next to the edits)."""
    intake.status = IntakeStatus.COMPLETED
    intake.completed_at = now
    db.add(Summary.from_ai_draft(intake.id, summary.draft.to_json(), summary.ai_model))
    audit_patient_action(db, AuditAction.INTAKE_COMPLETED, intake)


def save_turn(db: AsyncSession, intake: IntakeSession, result: TurnState, now: datetime) -> None:
    intake.transcript = dump_transcript(result["transcript"])
    intake.agent_state = dump_state(result["saved"])
    record_safety(db, intake, result.get("safety"), now)
    summary = result.get("summary")
    if summary is not None:
        complete_intake(db, intake, summary, now)


def build_turn_reply(intake: IntakeSession, result: TurnState) -> TurnReply:
    new_turns = result["transcript"][-len(result["replies"]) :] if result["replies"] else []
    return TurnReply(
        status=intake.status,
        replies=to_chat_messages(new_turns),
        finished=intake.status is IntakeStatus.COMPLETED,
        show_emergency_help=result.get("safety") in NEEDS_HELP,
    )


async def take_turn(
    db: AsyncSession,
    redis: Redis,
    patient: PatientIntake,
    answer: str | None,
    tools: AgentTools,
    source: MessageSource = MessageSource.TYPED,
) -> TurnReply:
    """Handle one patient message (or Finish when `answer` is None) and save the result. Commits.

    A spoken answer arrives here as the text the patient checked, so it takes exactly the same path as typing.
    """
    intake = patient.intake
    owner = await acquire_turn_lock(redis, intake)
    try:
        now = datetime.now(UTC)
        turn_input = build_turn_input(intake, answer, now, source)
        redaction_values = await trace_redaction_values(db, patient)
        await db.commit()  # end the read transaction: no database connection waits on the models
        with traced_run(redaction_values):
            result = await run_turn(turn_input, tools)
        await lock_intake(db, intake)
        ensure_still_open(intake)
        save_turn(db, intake, result, now)
        await db.commit()
    finally:
        await release_turn_lock(redis, intake, owner)
    return build_turn_reply(intake, result)
