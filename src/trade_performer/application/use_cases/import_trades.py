"""Import CSV or JSON trades (SRS Sections 5.1, 5.2, and 7.6). Preview first; nothing is stored until `commit`."""
from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from trade_performer.domain.enums import ImportProfile, RecordStatus, SourceFormat
from trade_performer.domain.models import Execution, FieldError
from trade_performer.domain.policies.duplicates import DuplicateChecker
from trade_performer.domain.policies.validation import RowRules, validate_row
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.infrastructure.ingestion.tabular import (
    SourceTable,
    UnsupportedFormat,
    apply_mapping,
    read_csv,
    read_json,
)
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database

from ..errors import ImportRejected, RepeatImport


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
    def __init__(self, db: Database, clock: SessionClock, max_mb: int = 25):
        self._db, self._clock, self._max_mb = db, clock, max_mb

    def read(self, content: bytes, source_format: SourceFormat) -> SourceTable:
        if len(content) > self._max_mb * 1024 * 1024:
            raise ImportRejected(f"The file is larger than {self._max_mb} MB.")
        try:
            return read_csv(content) if source_format is SourceFormat.CSV else read_json(content)
        except UnsupportedFormat as exc:
            raise ImportRejected(str(exc)) from exc

    def preview(self, session_id: UUID, file_name: str, content: bytes, source_format: SourceFormat, mapping: Mapping[str, str],
                rules: RowRules) -> Preview:
        table, file_hash = self.read(content, source_format), hashlib.sha256(content).hexdigest()
        with self._db.session() as s:
            earlier = repo.find_import(s, session_id, file_hash)
            checker = DuplicateChecker(repo.load_executions(s, session_id, active_only=False))
        rows = []
        for position, original in table.rows:
            executions, errors = validate_row(apply_mapping(original, dict(mapping)), rules)
            executions = [self._clock.stamp(e) for e in executions]
            status = RecordStatus.REJECTED
            if not errors:
                found = {checker.check(e) for e in executions}
                status = next((x for x in (RecordStatus.DUPLICATE, RecordStatus.CANDIDATE) if x in found), RecordStatus.ACCEPTED)
            rows.append(PreviewRow(position, original, status, executions, errors))
        return Preview(file_name, file_hash, source_format, rules, rows, earlier.import_id if earlier else None)

    def commit(self, session_id: UUID, preview: Preview, *, accept_candidates: Collection[int] = (), confirm_repeat: bool = False,
               is_synthetic: bool = False) -> ImportSummary:
        if preview.repeat_of is not None and not confirm_repeat:
            raise RepeatImport("This file was already imported in this session. Confirm to import it again.")
        records, executions = [], []
        for row in preview.rows:
            status = row.status
            if status is RecordStatus.CANDIDATE and row.position in accept_candidates:
                status = RecordStatus.ACCEPTED
            record_id = uuid4()
            records.append({"record_id": record_id, "source_position": row.position, "original_values": row.original, "status": status.value,
                            "errors": [{"code": e.code, "field": e.field, "original": e.original, "reason": e.reason} for e in row.errors]})
            if status is RecordStatus.ACCEPTED:
                executions += [(e, record_id, None) for e in row.executions]
        counts = {x: sum(r["status"] == x.value for r in records) for x in RecordStatus}
        duplicates = counts[RecordStatus.DUPLICATE] + counts[RecordStatus.CANDIDATE]
        file = {"source_format": preview.source_format.value, "profile": preview.rules.profile.value, "file_name": preview.file_name,
                "file_hash": preview.file_hash, "source_timezone": preview.rules.source_timezone, "is_synthetic": is_synthetic}
        try:
            with self._db.session() as s:
                row = t.DataImport(
                    session_id=session_id, **file, status="COMPLETED" if counts[RecordStatus.ACCEPTED] else "NOTHING_ACCEPTED", accepted_count=counts[RecordStatus.ACCEPTED],
                    rejected_count=counts[RecordStatus.REJECTED], duplicate_count=duplicates)
                s.add(row)
                s.flush()
                repo.bulk_insert(s, t.ImportRecord, [{**r, "import_id": row.import_id} for r in records])
                repo.add_executions(s, session_id, row.import_id, executions)
                repo.audit(s, "user", "IMPORT", str(row.import_id), row.status, accepted=row.accepted_count, rejected=row.rejected_count)
                return ImportSummary(row.import_id, row.accepted_count, row.rejected_count, duplicates)
        except Exception:
            repo.record_failed_import(self._db, session_id, **file)
            raise


__all__ = ["ImportProfile", "ImportSummary", "ImportTrades", "Preview", "PreviewRow"]
