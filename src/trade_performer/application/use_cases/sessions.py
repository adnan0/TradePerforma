"""The sessions of the local user. A session keeps one set of trades and its results together."""
from __future__ import annotations

from uuid import UUID

from ..errors import InvalidEntry, WrongSession
from ..ports.sessions import SessionInfo, SessionStore

LOCAL_USER = "Local user"                       # The app runs on one computer and has no accounts
LONGEST_NAME = 120


class Sessions:
    def __init__(self, store: SessionStore, is_maintainer: bool):
        self._store, self._role = store, "MAINTAINER" if is_maintainer else "USER"

    def list(self) -> list[SessionInfo]:
        return self._store.list(self._user())

    def get(self, session_id: UUID) -> SessionInfo:
        found = next((x for x in self.list() if x.session_id == session_id), None)
        if found is None:
            raise WrongSession("This session does not exist any more. Choose another one.")
        return found

    def create(self, name: str, is_practice: bool) -> SessionInfo:
        name = " ".join(name.split())
        if not name:
            raise InvalidEntry("Give the session a name.")
        if len(name) > LONGEST_NAME:
            raise InvalidEntry(f"The name of a session can have at most {LONGEST_NAME} characters.")
        return self._store.create(self._user(), name, is_practice)

    def delete(self, session_id: UUID) -> None:
        self._store.delete(self._user(), session_id)

    def _user(self) -> UUID:
        return self._store.user_id(LOCAL_USER, self._role)
