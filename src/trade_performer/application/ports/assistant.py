"""Ports for the assistant: the part that answers, which is in `agent`, and the stored conversations, whose adapter is
`infrastructure/persistence/conversation_store.py`."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, TypedDict
from uuid import UUID

MAX_HISTORY = 10                                # Earlier messages that a question is answered with
TOOL_TEXT = {"trade_efficiency_calculator": "Your results", "regime_alignment_checker": "Trend alignment", "market_data_retriever": "Market prices",
             "order_cost_estimator": "Order costs", "strategy_knowledge_search": "Your trading rules", "financial_research_search": "Knowledge base",
             "historical_event_comparator": "Historical events"}


def tool_text(name: str) -> str:
    """The name of a tool on screen."""
    return TOOL_TEXT.get(name, name.replace("_", " ").capitalize())


@dataclass(slots=True)
class ToolResult:
    """What a tool returned. `data` is shown to the model; `numbers` may be quoted in the answer."""
    tool: str
    arguments: dict[str, Any]
    ok: bool
    data: Any = None
    error_code: str | None = None
    error: str | None = None
    citations: list[dict[str, Any]] = field(default_factory=list)


class Reply(TypedDict):
    final_response: str
    grounding_status: str
    tool_results: list[ToolResult]
    citations: list[dict[str, Any]]
    warnings: list[str]


class Assistant(Protocol):
    def answer(self, question: str, session_id: UUID, run_id: UUID | None, history: list[dict[str, str]] = ...) -> Reply: ...


@dataclass(frozen=True, slots=True)
class StoredMessage:
    role: str                                   # user or assistant
    content: str
    tool_results: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    grounding_status: str | None
    latency_ms: int | None


@dataclass(frozen=True, slots=True)
class NewAnswer:
    text: str
    tool_results: Sequence[dict[str, Any]]
    citations: list[dict[str, Any]]
    grounding_status: str
    latency_ms: int


class ConversationStore(Protocol):
    def messages(self, session_id: UUID, conversation_id: UUID) -> list[StoredMessage]:
        """In order of time. Raises WrongSession when the conversation belongs to another session."""

    def save(self, session_id: UUID, run_id: UUID | None, conversation_id: UUID | None, question: str, answer: NewAnswer) -> UUID:
        """Add a question with its answer, all or nothing. Without `conversation_id` a new conversation starts. Gives its ID."""
