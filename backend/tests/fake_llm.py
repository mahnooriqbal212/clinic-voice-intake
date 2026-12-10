"""A scripted stand-in for a chat model, so agent tests never call Groq or OpenAI.

It is a real LangChain chat model (BaseChatModel), so it is called exactly like ChatGroq or ChatOpenAI.
"""

import asyncio
import json
from dataclasses import dataclass
from typing import Any

import httpx
import openai
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

FAKE_USAGE = {"input_tokens": 120, "output_tokens": 8, "total_tokens": 128}


@dataclass(frozen=True)
class Slow:
    """An outcome that arrives only after `seconds` (to test time limits)."""

    seconds: float
    then: str = "{}"


class ScriptedModel(BaseChatModel):
    """Each call takes the next outcome: a reply text, an exception to raise, or Slow(...).

    `prompts` records the messages of every call, so tests can check what was sent.
    """

    outcomes: list[Any] = Field(default_factory=list)
    prompts: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        raise NotImplementedError("the app only calls models asynchronously")

    async def _agenerate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.prompts.append(messages)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Slow):
            await asyncio.sleep(outcome.seconds)
            outcome = outcome.then
        if isinstance(outcome, BaseException):
            raise outcome
        message = AIMessage(content=outcome, usage_metadata=FAKE_USAGE)
        return ChatResult(generations=[ChatGeneration(message=message)])

    @property
    def calls(self) -> int:
        return len(self.prompts)

    def prompt_text(self, call: int = -1) -> str:
        """Every message of one call joined into one text."""
        return "\n".join(str(message.content) for message in self.prompts[call])

    def system_text(self, call: int = -1) -> str:
        return str(self.prompts[call][0].content)

    def human_text(self, call: int = -1) -> str:
        return str(self.prompts[call][-1].content)


def scripted(*outcomes: Any) -> ScriptedModel:
    return ScriptedModel(outcomes=list(outcomes))


def json_reply(**fields: Any) -> str:
    """A reply text holding these fields as JSON."""
    return json.dumps(fields, ensure_ascii=False)


def provider_timeout() -> openai.APITimeoutError:
    """The error the OpenAI client raises when the provider is too slow."""
    return openai.APITimeoutError(request=httpx.Request("POST", "https://llm.test/v1/chat/completions"))
