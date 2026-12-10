"""Helpers for running the intake graph with scripted models (no real model or Pinecone calls)."""

from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.agent.graph import AgentTools, TurnState
from app.agent.retriever import GuidelineMatch
from app.agent.schemas import SavedState, Speaker, TranscriptTurn, new_turn
from app.agent.texts import FixedText, fixed_text
from app.db.models import IntakeLanguage
from tests.fake_llm import ScriptedModel, json_reply, scripted

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
GUIDELINE = GuidelineMatch(document="headache", section="Onset", text="Headache: Onset\nAsk when it began.", score=0.88)


@dataclass
class FakeSearch:
    """A guideline search that records every topic it was asked for."""

    matches: list[GuidelineMatch] = field(default_factory=lambda: [GUIDELINE])
    topics: list[str] = field(default_factory=list)

    async def __call__(self, topic: str) -> list[GuidelineMatch]:
        self.topics.append(topic)
        return self.matches


@dataclass
class FakeAgent:
    """One scripted model per job plus the fake search, bundled as AgentTools."""

    emergency: ScriptedModel = field(default_factory=scripted)
    extraction: ScriptedModel = field(default_factory=scripted)
    question: ScriptedModel = field(default_factory=scripted)
    summary: ScriptedModel = field(default_factory=scripted)
    search: FakeSearch = field(default_factory=FakeSearch)
    max_patient_turns: int = 20

    def tools(self) -> AgentTools:
        return AgentTools(
            search=self.search,
            max_patient_turns=self.max_patient_turns,
            emergency_model=self.emergency,
            extraction_model=self.extraction,
            question_model=self.question,
            summary_model=self.summary,
        )

    def script_turn(self, emergency=False, updates=None, question="When did it start?", **flags) -> None:
        """Queue the replies of one ordinary patient message."""
        self.emergency.outcomes.append(json_reply(emergency=emergency))
        self.extraction.outcomes.append(json_reply(updates=updates or {}, **flags))
        if question is not None:
            self.question.outcomes.append(json_reply(question=question))


def greeting_transcript(language: IntakeLanguage = IntakeLanguage.ENGLISH) -> list[TranscriptTurn]:
    return [new_turn(Speaker.ASSISTANT, fixed_text(FixedText.GREETING, language), NOW)]


def turn_input(
    answer: str | None,
    saved: SavedState | None = None,
    transcript: list[TranscriptTurn] | None = None,
    language: IntakeLanguage = IntakeLanguage.ENGLISH,
) -> TurnState:
    return {
        "language": language,
        "now": NOW,
        "answer": answer,
        "transcript": transcript if transcript is not None else greeting_transcript(language),
        "saved": saved or SavedState(),
        "replies": [],
    }
