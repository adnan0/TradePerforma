"""Port for the trades of a session: what was imported, and the fills that came with it. The adapter is `infrastructure/persistence/trade_store.py`."""
from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from trade_performer.domain.enums import RecordStatus
from trade_performer.domain.models import Execution, FieldError
from trade_performer.domain.services.fix_lifecycle import OrderLifecycle
from trade_performer.domain.services.fix_parser import FixMessage


@dataclass(frozen=True, slots=True)
class ImportInfo:
    """A file, a FIX log, or a trade ticket that was imported."""
    import_id: UUID
    source_format: str
    profile: str
    file_name: str
    status: str
    accepted_count: int
    rejected_count: int
    duplicate_count: int
    is_synthetic: bool                          # Demo data
    created_at: datetime


@dataclass(frozen=True, slots=True)
class SessionTrades:
    """Everything that the blotter is built from, read together."""
    imports: list[ImportInfo]                   # The latest first
    fills: list[Execution]                      # Only active ones, in order of time
    origins: dict[UUID, tuple[UUID, UUID | None]]               # Of each fill: its import, and its order when the import was a FIX log
    algorithm_messages: list[tuple[UUID, dict[str, str]]]       # The tags of every FIX message that names an algorithm, each with its order, in the sequence of the log


@dataclass(frozen=True, slots=True)
class FileLine:
    position: int                               # In the file
    at: datetime                                # Of the first fill that it describes
    values: dict[str, Any]


@dataclass(frozen=True, slots=True)
class OriginalData:
    messages: list[tuple[str, dict[str, str]]]  # The text of a FIX message, and its tags
    lines: list[FileLine]


@dataclass(frozen=True, slots=True)
class NewImport:
    """What is kept about a file, whether its import succeeds or not."""
    source_format: str
    profile: str
    file_name: str
    file_hash: str
    source_timezone: str | None
    is_synthetic: bool


@dataclass(frozen=True, slots=True)
class ImportCounts:
    accepted: int
    rejected: int
    duplicates: int


@dataclass(frozen=True, slots=True)
class NewRow:
    """A row of a file. Every row is kept, and only an accepted one has fills."""
    position: int
    original: dict[str, str]
    status: RecordStatus
    errors: Sequence[FieldError] = ()
    fills: Sequence[Execution] = ()


@dataclass(frozen=True, slots=True)
class NewFixLog:
    messages: Sequence[FixMessage]
    orders: Sequence[OrderLifecycle]
    private_tags: Collection[str] = field(default_factory=set)  # These are kept in the raw text only


class TradeStore(Protocol):
    def imports(self, session_id: UUID) -> list[ImportInfo]:
        """The latest first."""

    def find_import(self, session_id: UUID, file_hash: str) -> UUID | None:
        """The earlier import of the same file. A failed one stored nothing, so it does not count."""

    def fills(self, session_id: UUID, import_ids: Sequence[UUID] | None = None, active_only: bool = True) -> list[Execution]:
        """In order of time."""

    def has_fills(self, session_id: UUID, symbol: str) -> bool:
        """Active ones."""

    def session_trades(self, session_id: UUID) -> SessionTrades: ...

    def original_data(self, session_id: UUID, fills: Collection[UUID], fix_logs: Collection[UUID]) -> OriginalData:
        """What came in with these fills. `fix_logs`: those of their imports that are FIX logs."""

    def save_rows(self, session_id: UUID, file: NewImport, counts: ImportCounts, status: str, rows: Sequence[NewRow]) -> UUID:
        """All or nothing. Gives the ID of the import."""

    def save_fix_log(self, session_id: UUID, file: NewImport, counts: ImportCounts, log: NewFixLog) -> tuple[UUID, list[str]]:
        """All or nothing. An order that an earlier log had already is not stored twice, but its new fills are. Gives the ID of the import, and these orders."""

    def record_failure(self, session_id: UUID, file: NewImport) -> None:
        """The import itself was undone. This leaves a line in the history that says so."""

    def delete_ticket(self, session_id: UUID, import_id: UUID, profile: str, notice: str) -> None:
        """With its messages and fills. The runs that used it get the notice once. Raises WrongSession when the session has no import with this profile."""
