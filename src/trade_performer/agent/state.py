from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict
from uuid import UUID

Intent = Literal["ANALYTICS", "RESEARCH", "MIXED", "MARKET_DATA", "EVENT", "UNSUPPORTED"]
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


class AgentState(TypedDict, total=False):
    session_id: UUID                        # Set by the application, never by the model
    run_id: UUID | None
    user_question: str
    history: list[dict[str, str]]
    deadline: float
    rounds: int                             # How often tools were chosen
    intent: Intent
    clarification: str | None
    tool_requests: list[dict[str, Any]]
    tool_results: list[ToolResult]
    citations: list[dict[str, Any]]
    warnings: list[str]
    draft: str
    problems: list[str]
    compose_attempts: int
    grounding_status: str
    final_response: str
