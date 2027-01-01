"""The conversations with the assistant in PostgreSQL: the adapter for the port `ConversationStore`."""
from __future__ import annotations

from uuid import UUID

from trade_performer.application.errors import WrongSession
from trade_performer.application.jsonable import jsonable
from trade_performer.application.ports.assistant import NewAnswer, StoredMessage

from . import repository as repo
from . import tables as t
from .database import Database


class SqlConversationStore:
    def __init__(self, db: Database):
        self._db = db

    def messages(self, session_id: UUID, conversation_id: UUID) -> list[StoredMessage]:
        m = t.ChatMessage
        with self._db.session() as s:
            c = s.get(t.Conversation, conversation_id)
            if c is None or c.session_id != session_id:
                raise WrongSession("This conversation does not belong to the current session.")
            return repo.read(s, StoredMessage, m, m.conversation_id == conversation_id, order_by=(m.created_at, m.role.desc()))

    def save(self, session_id: UUID, run_id: UUID | None, conversation_id: UUID | None, question: str, answer: NewAnswer) -> UUID:
        with self._db.session() as s:
            if conversation_id is None:
                row = t.Conversation(session_id=session_id, run_id=run_id, title=question[:80])
                s.add(row)
                s.flush()
                conversation_id = row.conversation_id
            s.add(t.ChatMessage(conversation_id=conversation_id, role="user", content=question))
            s.flush()
            s.add(t.ChatMessage(conversation_id=conversation_id, role="assistant", content=answer.text, tool_results=jsonable(answer.tool_results),
                                citations=answer.citations, grounding_status=answer.grounding_status, latency_ms=answer.latency_ms))
        return conversation_id
