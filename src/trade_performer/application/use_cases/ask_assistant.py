"""Answer one question and keep the conversation (SRS Section 6)."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select

from trade_performer.agent.graph import MAX_HISTORY, Assistant
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database

from ..errors import AppError, WrongSession


@dataclass(frozen=True, slots=True)
class AssistantAnswer:
    conversation_id: UUID
    text: str
    grounding_status: str
    tools: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    warnings: list[str]


class AskAssistant:
    def __init__(self, db: Database, make_assistant: Callable[[], Assistant], check_budget: Callable[[], None] = lambda: None):
        self._db, self._make, self._check_budget = db, make_assistant, check_budget
        self._assistant: Assistant | None = None

    def execute(self, session_id: UUID, run_id: UUID | None, question: str, conversation_id: UUID | None = None) -> AssistantAnswer:
        question = question.strip()
        if not question or len(question) > 2000:
            raise AppError("Ask a question of up to 2,000 characters.", "INVALID_VALUE")
        if self._assistant is None:
            self._assistant = self._make()
        self._check_budget()
        with self._db.session() as s:
            if run_id is not None:
                repo.get_run(s, run_id, session_id)
            history = [{"role": m.role, "content": m.content} for m in self.messages(session_id, conversation_id)] if conversation_id else []
        started = time.perf_counter()
        state = self._assistant.answer(question, session_id, run_id, history[-MAX_HISTORY:])
        latency = round((time.perf_counter() - started) * 1000)
        tools = [{"tool": r.tool, "arguments": r.arguments, "ok": r.ok, "error": r.error, "data": r.data} for r in state["tool_results"]]
        with self._db.session() as s:
            if conversation_id is None:
                row = t.Conversation(session_id=session_id, run_id=run_id, title=question[:80])
                s.add(row)
                s.flush()
                conversation_id = row.conversation_id
            s.add(t.ChatMessage(conversation_id=conversation_id, role="user", content=question))
            s.flush()
            s.add(t.ChatMessage(conversation_id=conversation_id, role="assistant", content=state["final_response"], tool_results=repo.jsonable(tools),
                                citations=state["citations"], grounding_status=state["grounding_status"], latency_ms=latency))
        return AssistantAnswer(conversation_id, state["final_response"], state["grounding_status"], tools, state["citations"], state["warnings"])

    def messages(self, session_id: UUID, conversation_id: UUID) -> list[t.ChatMessage]:
        with self._db.session() as s:
            c = s.get(t.Conversation, conversation_id)
            if c is None or c.session_id != session_id:
                raise WrongSession("This conversation does not belong to the current session.")
            return list(s.scalars(select(t.ChatMessage).where(t.ChatMessage.conversation_id == conversation_id).order_by(t.ChatMessage.created_at,
                                                                                                                         t.ChatMessage.role.desc())))
