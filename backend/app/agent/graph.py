"""The intake agent as a LangGraph graph. One run handles one patient message (or the Finish button).

    START --answer--> check_answer -> extract_answers -> decide_next --continue--> search_guidelines
      |                                                     |                          |
      |                                                   finish                ask_next_question
      |                                                     v                          |
      +----Finish pressed-------------------------------> finish                       |
                                                            |                          |
                                                            +--> record_replies <------+--> END

- check_answer: the emergency check runs on every answer, first. An emergency or a failed check adds a fixed
  message, and the conversation still continues.
- extract_answers: the answer becomes structured notes; a request for advice adds the fixed refusal.
- decide_next: plain code decides whether to end (plan complete, patient wants to stop, message limit).
- search_guidelines: the guideline retriever with the short English topic the extractor chose; the patient's
  own words never reach the search. Repeat topics are answered by the Redis cache.
- ask_next_question: one question about the next missing field (the advice guard checks it).
- finish: the summary drafter writes the doctor's draft, and the closing message is added.

Consent and the greeting happen before the first run; doctor review happens after the last one.
The graph keeps no state of its own: the caller loads and saves everything (encrypted in Postgres).
"""

import operator
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Literal, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agent.emergency import check_for_emergency
from app.agent.extraction import extract_answers as extract_from_answer
from app.agent.questions import write_next_question
from app.agent.retriever import GuidelineMatch
from app.agent.schemas import (
    QUESTION_PLAN,
    MessageSource,
    SafetyResult,
    SavedState,
    Speaker,
    TranscriptTurn,
    missing_fields,
    new_turn,
)
from app.agent.summary import DraftedSummary, EndReason, draft_summary
from app.agent.texts import FixedText, fixed_text
from app.db.models import IntakeLanguage

MAX_ASKS_PER_FIELD = 2  # a field asked about this often without an answer is skipped
GENERAL_TOPIC = "general history taking"  # searched until the extractor names the complaint
SAFETY_MESSAGES = {SafetyResult.EMERGENCY: FixedText.EMERGENCY, SafetyResult.FAILED: FixedText.CHECK_FAILED}
TOOLS_KEY = "agent_tools"

type GuidelineSearch = Callable[[str], Awaitable[list[GuidelineMatch]]]


@dataclass(frozen=True, slots=True)
class AgentTools:
    """What the graph calls. A model left as None means the job's configured model (tests pass fakes)."""

    search: GuidelineSearch
    max_patient_turns: int
    emergency_model: BaseChatModel | None = None
    extraction_model: BaseChatModel | None = None
    question_model: BaseChatModel | None = None
    summary_model: BaseChatModel | None = None


class TurnState(TypedDict, total=False):
    """Everything one run reads and writes. `replies` collects the assistant's new messages in order."""

    language: IntakeLanguage
    now: datetime
    answer: str | None  # None: the patient pressed Finish
    source: MessageSource  # typed or spoken (missing means typed)
    transcript: list[TranscriptTurn]
    saved: SavedState
    safety: SafetyResult | None
    wants_to_stop: bool
    guidelines: list[GuidelineMatch]
    replies: Annotated[list[str], operator.add]
    end_reason: EndReason | None
    summary: DraftedSummary | None


def tools_from(config: RunnableConfig) -> AgentTools:
    return config["configurable"][TOOLS_KEY]


def last_question(transcript: list[TranscriptTurn]) -> str | None:
    """The newest assistant message: the question the patient is answering."""
    return next((turn.text for turn in reversed(transcript) if turn.role is Speaker.ASSISTANT), None)


def skipped_fields(saved: SavedState) -> frozenset[str]:
    return frozenset(field for field, count in saved.ask_counts.items() if count >= MAX_ASKS_PER_FIELD)


def next_field(saved: SavedState) -> str | None:
    """The first planned field that is still missing and was not asked about too often."""
    return next(iter(missing_fields(saved.answers, skipped_fields(saved))), None)


def end_reason_for(state: TurnState, max_patient_turns: int) -> EndReason | None:
    saved = state["saved"]
    if state.get("wants_to_stop"):
        return EndReason.PATIENT_STOPPED
    if saved.patient_turns >= max_patient_turns:
        return EndReason.TURN_LIMIT
    if next_field(saved) is None:
        return EndReason.PLAN_COMPLETE
    return None


# --- nodes: each returns only the keys it changes ---


async def check_answer(state: TurnState, config: RunnableConfig) -> TurnState:
    """Emergency check on the answer, then the answer joins the transcript with its result."""
    answer, transcript = state["answer"] or "", state["transcript"]
    safety = await check_for_emergency(last_question(transcript), answer, tools_from(config).emergency_model)
    source = state.get("source", MessageSource.TYPED)
    patient_turn = new_turn(Speaker.PATIENT, answer, state["now"], safety, source)
    replies = [fixed_text(SAFETY_MESSAGES[safety], state["language"])] if safety in SAFETY_MESSAGES else []
    return {"safety": safety, "transcript": [*transcript, patient_turn], "replies": replies}


async def extract_answers(state: TurnState, config: RunnableConfig) -> TurnState:
    """Turn the answer into notes and count the patient's message."""
    saved, transcript = state["saved"], state["transcript"]
    question = last_question(transcript[:-1])  # the question before the patient's new message
    asked_field = saved.last_asked_field or QUESTION_PLAN[0]  # the greeting asks for the main problem
    result = await extract_from_answer(
        question, state["answer"] or "", saved.answers, tools_from(config).extraction_model, asked_field
    )
    updated = saved.model_copy(
        update={
            "answers": result.answers,
            "patient_turns": saved.patient_turns + 1,
            "asked_for_advice": saved.asked_for_advice or result.asked_for_advice,
        }
    )
    replies = [fixed_text(FixedText.ADVICE_REFUSAL, state["language"])] if result.asked_for_advice else []
    return {"saved": updated, "wants_to_stop": result.wants_to_stop, "replies": replies}


async def decide_next(state: TurnState, config: RunnableConfig) -> TurnState:
    return {"end_reason": end_reason_for(state, tools_from(config).max_patient_turns)}


async def search_guidelines(state: TurnState, config: RunnableConfig) -> TurnState:
    topic = state["saved"].answers.complaint_topic or GENERAL_TOPIC
    return {"guidelines": await tools_from(config).search(topic)}


async def ask_next_question(state: TurnState, config: RunnableConfig) -> TurnState:
    saved = state["saved"]
    field = next_field(saved)
    if field is None:  # decide_next ends the intake before this point when no field is left
        raise RuntimeError("No field is left to ask about.")
    question = await write_next_question(
        field,
        saved.answers,
        state["transcript"],
        state.get("guidelines", []),
        state["language"],
        tools_from(config).question_model,
    )
    counts = {**saved.ask_counts, field: saved.ask_counts.get(field, 0) + 1}
    updated = saved.model_copy(update={"ask_counts": counts, "last_asked_field": field})
    return {"saved": updated, "replies": [question.text]}


async def finish(state: TurnState, config: RunnableConfig) -> TurnState:
    """Draft the doctor's summary and say goodbye."""
    end_reason = state.get("end_reason") or EndReason.FINISH_PRESSED
    summary = await draft_summary(
        state["transcript"], state["saved"], end_reason, state["language"], tools_from(config).summary_model
    )
    return {
        "end_reason": end_reason,
        "summary": summary,
        "replies": [fixed_text(FixedText.CLOSING, state["language"])],
    }


async def record_replies(state: TurnState) -> TurnState:
    """Add the assistant's new messages to the transcript, in the order they were made."""
    new_turns = [new_turn(Speaker.ASSISTANT, text, state["now"]) for text in state.get("replies", [])]
    return {"transcript": [*state["transcript"], *new_turns]}


# --- routes ---


def route_start(state: TurnState) -> Literal["check_answer", "finish"]:
    return "finish" if state.get("answer") is None else "check_answer"


def route_after_decision(state: TurnState) -> Literal["finish", "search_guidelines"]:
    return "finish" if state.get("end_reason") else "search_guidelines"


@lru_cache
def get_turn_graph() -> CompiledStateGraph:
    """The compiled graph, built once. No checkpointer: state lives encrypted in Postgres."""
    graph = StateGraph(TurnState)
    for node in (check_answer, extract_answers, decide_next, search_guidelines, ask_next_question, finish, record_replies):
        graph.add_node(node.__name__, node)
    graph.add_conditional_edges(START, route_start)
    graph.add_edge("check_answer", "extract_answers")
    graph.add_edge("extract_answers", "decide_next")
    graph.add_conditional_edges("decide_next", route_after_decision)
    graph.add_edge("search_guidelines", "ask_next_question")
    graph.add_edge("ask_next_question", "record_replies")
    graph.add_edge("finish", "record_replies")
    graph.add_edge("record_replies", END)
    return graph.compile()


async def run_turn(state: TurnState, tools: AgentTools) -> TurnState:
    """Run the graph once. Returns the full state after the run."""
    config: RunnableConfig = {"configurable": {TOOLS_KEY: tools}, "run_name": "intake-turn"}
    return await get_turn_graph().ainvoke(state, config=config)
