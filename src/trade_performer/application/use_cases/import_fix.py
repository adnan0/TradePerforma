"""Import a FIX log: keep every message, rebuild orders, and store the fills (SRS Section 5.3)."""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from uuid import UUID

from trade_performer.domain.enums import FixStatus, ImportProfile, SourceFormat
from trade_performer.domain.services.fix_lifecycle import LifecycleReconstructor, OrderLifecycle
from trade_performer.domain.services.fix_parser import FixMessage, parse_log
from trade_performer.domain.services.sessions import SessionClock

from ..errors import ImportRejected, RepeatImport
from ..ports.trades import ImportCounts, NewFixLog, NewImport, TradeStore

# Tags that can identify a person or account are kept in the raw text only.
PRIVATE_TAGS = {"1", "50", "57", "95", "96", "109", "115", "116", "128", "129", "553", "554", "925"}


@dataclass(slots=True)
class FixImportResult:
    messages: list[FixMessage]
    orders: list[OrderLifecycle]
    warnings: list[tuple[int, str, str]]
    import_id: UUID | None = None
    skipped_orders: list[str] = field(default_factory=list)
    repeat_of: UUID | None = None                       # The earlier import of the same log

    @property
    def status_counts(self) -> Counter[FixStatus]:
        return Counter(m.status for m in self.messages)


class ImportFix:
    def __init__(self, store: TradeStore, clock: SessionClock, max_mb: int = 25):
        self._store, self._clock, self._max_mb = store, clock, max_mb

    def _parse(self, session_id: UUID, text: str, default_appl_ver_id: str | None) -> FixImportResult:
        messages = parse_log(text, default_appl_ver_id)
        if not messages:
            raise ImportRejected("No FIX messages were found.")
        known = {(e.broker, e.exec_id, e.trade_date) for e in self._store.fills(session_id, active_only=False) if e.exec_id}
        result = LifecycleReconstructor(self._clock, known).run(messages)
        return FixImportResult(messages, result.orders, result.warnings)

    def preview(self, session_id: UUID, content: bytes, default_appl_ver_id: str | None = None) -> FixImportResult:
        result = self._parse(session_id, self._decode(content), default_appl_ver_id)
        result.repeat_of = self._store.find_import(session_id, hashlib.sha256(content).hexdigest())
        return result

    def _decode(self, content: bytes) -> str:
        if len(content) > self._max_mb * 1024 * 1024:
            raise ImportRejected(f"The log is larger than {self._max_mb} MB.")
        return content.decode("utf-8-sig", errors="surrogateescape").encode("utf-8", errors="replace").decode("utf-8")

    def execute(self, session_id: UUID, file_name: str, content: bytes, *, default_appl_ver_id: str | None = None,
                confirm_repeat: bool = False, is_synthetic: bool = False, profile: str = ImportProfile.EXECUTION.value) -> FixImportResult:
        file_hash = hashlib.sha256(content).hexdigest()
        if self._store.find_import(session_id, file_hash) and not confirm_repeat:
            raise RepeatImport("This log was already imported in this session. Confirm to import it again.")
        result = self._parse(session_id, self._decode(content), default_appl_ver_id)
        n = result.status_counts
        accepted, duplicates = n[FixStatus.VALID] + n[FixStatus.UNSUPPORTED_TYPE], n[FixStatus.DUPLICATE] + n[FixStatus.REPLAY]
        counts = ImportCounts(accepted, len(result.messages) - duplicates - accepted, duplicates)
        file = NewImport(SourceFormat.FIX.value, profile, file_name, file_hash, "UTC", is_synthetic)
        try:
            result.import_id, result.skipped_orders = self._store.save_fix_log(session_id, file, counts, NewFixLog(result.messages, result.orders, PRIVATE_TAGS))
        except Exception:
            self._store.record_failure(session_id, file)
            raise
        return result
