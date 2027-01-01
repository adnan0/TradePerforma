"""Answer one question and keep the conversation (SRS Section 6)."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from ..errors import AppError
from ..ports.assistant import MAX_HISTORY, Assistant, ConversationStore, NewAnswer, StoredMessage
from ..ports.runs import RunStore


@dataclass(frozen=True, slots=True)
class AssistantAnswer:
    conversation_id: UUID
    text: str
    grounding_status: str
    tools: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    warnings: list[str]


class AskAssistant:
    def __init__(self, store: ConversationStore, runs: RunStore, make_assistant: Callable[[], Assistant], check_budget: Callable[[], None] = lambda: None):
        self._store, self._runs, self._make, self._check_budget = store, runs, make_assistant, check_budget
        self._assistant: Assistant | None = None

    def execute(self, session_id: UUID, run_id: UUID | None, question: str, conversation_id: UUID | None = None) -> AssistantAnswer:
        question = question.strip()
        if not question or len(question) > 2000:
            raise AppError("Ask a question of up to 2,000 characters.", "INVALID_VALUE")
        if self._assistant is None:
            self._assistant = self._make()
        self._check_budget()
        if run_id is not None:
            self._runs.run(session_id, run_id)              # Refuses a run of another session
        history = [{"role": m.role, "content": m.content} for m in self.messages(session_id, conversation_id)] if conversation_id else []
        started = time.perf_counter()
        state = self._assistant.answer(question, session_id, run_id, history[-MAX_HISTORY:])
        latency = round((time.perf_counter() - started) * 1000)
        tools = [{"tool": r.tool, "arguments": r.arguments, "ok": r.ok, "error": r.error, "data": r.data} for r in state["tool_results"]]
        conversation_id = self._store.save(session_id, run_id, conversation_id, question, NewAnswer(
            state["final_response"], tools, state["citations"], state["grounding_status"], latency))
        return AssistantAnswer(conversation_id, state["final_response"], state["grounding_status"], tools, state["citations"], state["warnings"])

    def messages(self, session_id: UUID, conversation_id: UUID) -> list[StoredMessage]:
        return self._store.messages(session_id, conversation_id)
