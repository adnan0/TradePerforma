"""Port for the sessions of a user. The adapter is in `infrastructure/persistence/session_store.py`."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class SessionInfo:
    session_id: UUID
    name: str
    is_practice: bool                           # Simulated, not live, trading
    created_at: datetime


class SessionStore(Protocol):
    def user_id(self, name: str, role: str) -> UUID:
        """The user of this name, who is created when there is none yet."""

    def list(self, user_id: UUID) -> list[SessionInfo]:
        """The newest first."""

    def create(self, user_id: UUID, name: str, is_practice: bool) -> SessionInfo: ...

    def delete(self, user_id: UUID, session_id: UUID) -> None:
        """With everything that belongs to it. Raises WrongSession when the user has no such session."""
