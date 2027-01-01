"""Import CSV or JSON trades (SRS Sections 5.1, 5.2, and 7.6). Preview first; nothing is stored until `commit`."""
from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from uuid import UUID

from trade_performer.domain.enums import ImportProfile, RecordStatus, SourceFormat
from trade_performer.domain.models import Execution, FieldError
from trade_performer.domain.policies.duplicates import DuplicateChecker
from trade_performer.domain.policies.validation import RowRules, validate_row
from trade_performer.domain.services.sessions import SessionClock

from ..column_mapping import MappingSuggestion, apply_mapping, suggest_mapping
from ..errors import ImportRejected, RepeatImport
from ..ports.files import SourceTable, TableReader, UnsupportedFormat
from ..ports.trades import ImportCounts, NewImport, NewRow, TradeStore


@dataclass(slots=True)
class PreviewRow:
    position: int
    original: dict[str, str]
    status: RecordStatus
    executions: list[Execution] = field(default_factory=list)
    errors: list[FieldError] = field(default_factory=list)


@dataclass(slots=True)
class Preview:
    file_name: str
    file_hash: str
    source_format: SourceFormat
    rules: RowRules
    rows: list[PreviewRow]
    repeat_of: UUID | None = None

    def count(self, status: RecordStatus) -> int:
        return sum(r.status is status for r in self.rows)


@dataclass(frozen=True, slots=True)
class ImportSummary:
    import_id: UUID
    accepted: int
    rejected: int
    duplicates: int


class ImportTrades:
    def __init__(self, store: TradeStore, read_table: TableReader, clock: SessionClock, max_mb: int = 25):
        self._store, self._read_table, self._clock, self._max_mb = store, read_table, clock, max_mb

    def read(self, content: bytes, source_format: SourceFormat) -> SourceTable:
        if len(content) > self._max_mb * 1024 * 1024:
            raise ImportRejected(f"The file is larger than {self._max_mb} MB.")
        try:
            return self._read_table(content, source_format)
        except UnsupportedFormat as exc:
            raise ImportRejected(str(exc)) from exc

    def suggest(self, table: SourceTable, profile: ImportProfile | None = None) -> MappingSuggestion:
        """Which column could hold which value."""
        return suggest_mapping(table, profile)

    def preview(self, session_id: UUID, file_name: str, content: bytes, source_format: SourceFormat, mapping: Mapping[str, str],
                rules: RowRules) -> Preview:
        table, file_hash = self.read(content, source_format), hashlib.sha256(content).hexdigest()
        earlier, checker = self._store.find_import(session_id, file_hash), DuplicateChecker(self._store.fills(session_id, active_only=False))
        rows = []
        for position, original in table.rows:
            executions, errors = validate_row(apply_mapping(original, dict(mapping)), rules)
            executions = [self._clock.stamp(e) for e in executions]
            status = RecordStatus.REJECTED
            if not errors:
                found = {checker.check(e) for e in executions}
                status = next((x for x in (RecordStatus.DUPLICATE, RecordStatus.CANDIDATE) if x in found), RecordStatus.ACCEPTED)
            rows.append(PreviewRow(position, original, status, executions, errors))
        return Preview(file_name, file_hash, source_format, rules, rows, earlier)

    def commit(self, session_id: UUID, preview: Preview, *, accept_candidates: Collection[int] = (), confirm_repeat: bool = False,
               is_synthetic: bool = False) -> ImportSummary:
        if preview.repeat_of is not None and not confirm_repeat:
            raise RepeatImport("This file was already imported in this session. Confirm to import it again.")
        rows = []
        for row in preview.rows:
            accepted = row.status is RecordStatus.ACCEPTED or row.status is RecordStatus.CANDIDATE and row.position in accept_candidates
            rows.append(NewRow(row.position, row.original, RecordStatus.ACCEPTED if accepted else row.status, row.errors, row.executions if accepted else ()))
        n = {x: sum(r.status is x for r in rows) for x in RecordStatus}
        counts = ImportCounts(n[RecordStatus.ACCEPTED], n[RecordStatus.REJECTED], n[RecordStatus.DUPLICATE] + n[RecordStatus.CANDIDATE])
        file = NewImport(preview.source_format.value, preview.rules.profile.value, preview.file_name, preview.file_hash, preview.rules.source_timezone, is_synthetic)
        try:
            import_id = self._store.save_rows(session_id, file, counts, "COMPLETED" if counts.accepted else "NOTHING_ACCEPTED", rows)
        except Exception:
            self._store.record_failure(session_id, file)
            raise
        return ImportSummary(import_id, counts.accepted, counts.rejected, counts.duplicates)


__all__ = ["ImportProfile", "ImportSummary", "ImportTrades", "Preview", "PreviewRow"]
