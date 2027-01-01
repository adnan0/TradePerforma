"""The sessions of a user in PostgreSQL: the adapter for the port `SessionStore`."""
from __future__ import annotations

from uuid import UUID

from trade_performer.application.ports.sessions import SessionInfo

from . import repository as repo
from . import tables as t
from .database import Database


def _info(row: t.AnalysisSession) -> SessionInfo:
    return SessionInfo(row.session_id, row.name, row.is_practice, row.created_at)


class SqlSessionStore:
    def __init__(self, db: Database):
        self._db = db

    def user_id(self, name: str, role: str) -> UUID:
        with self._db.session() as s:
            return repo.ensure_user(s, name, role).user_id

    def list(self, user_id: UUID) -> list[SessionInfo]:
        with self._db.session() as s:
            return [_info(x) for x in repo.list_sessions(s, user_id)]

    def create(self, user_id: UUID, name: str, is_practice: bool) -> SessionInfo:
        with self._db.session() as s:
            row = repo.create_session(s, user_id, name, is_practice)
            s.refresh(row)                      # The database sets the time
            return _info(row)

    def delete(self, user_id: UUID, session_id: UUID) -> None:
        with self._db.session() as s:
            repo.delete_session(s, user_id, session_id)
