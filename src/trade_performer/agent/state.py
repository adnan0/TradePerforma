from __future__ import annotations

from typing import Any, Literal, TypedDict
from uuid import UUID

from trade_performer.application.ports.assistant import ToolResult

Intent = Literal["ANALYTICS", "RESEARCH", "MIXED", "MARKET_DATA", "EVENT", "UNSUPPORTED"]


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
