"""Import a FIX log: keep every message, rebuild orders, and store the fills (SRS Section 5.3)."""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from sqlalchemy import insert

from trade_performer.domain.enums import FixStatus, ImportProfile, SourceFormat
from trade_performer.domain.services.fix_lifecycle import LifecycleReconstructor, OrderLifecycle
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.infrastructure.ingestion.fix_parser import FixMessage, parse_log
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database

from ..errors import ImportRejected, RepeatImport

# Tags that can identify a person or account are kept in the raw text only.
PRIVATE_TAGS = {"1", "50", "57", "95", "96", "109", "115", "116", "128", "129", "553", "554", "925"}


@dataclass(slots=True)
class FixImportResult:
    messages: list[FixMessage]
    orders: list[OrderLifecycle]
    warnings: list[tuple[int, str, str]]
    import_id: UUID | None = None
    skipped_orders: list[str] = field(default_factory=list)

    @property
    def status_counts(self) -> Counter[FixStatus]:
        return Counter(m.status for m in self.messages)


class ImportFix:
    def __init__(self, db: Database, clock: SessionClock, max_mb: int = 25):
        self._db, self._clock, self._max_mb = db, clock, max_mb

    def _parse(self, session_id: UUID, text: str, default_appl_ver_id: str | None) -> FixImportResult:
        messages = parse_log(text, default_appl_ver_id)
        if not messages:
            raise ImportRejected("No FIX messages were found.")
        with self._db.session() as s:
            known = {(e.broker, e.exec_id, e.trade_date) for e in repo.load_executions(s, session_id, active_only=False) if e.exec_id}
        result = LifecycleReconstructor(self._clock, known).run(messages)
        return FixImportResult(messages, result.orders, result.warnings)

    def preview(self, session_id: UUID, content: bytes, default_appl_ver_id: str | None = None) -> FixImportResult:
        return self._parse(session_id, self._decode(content), default_appl_ver_id)

    def _decode(self, content: bytes) -> str:
        if len(content) > self._max_mb * 1024 * 1024:
            raise ImportRejected(f"The log is larger than {self._max_mb} MB.")
        return content.decode("utf-8-sig", errors="surrogateescape").encode("utf-8", errors="replace").decode("utf-8")

    def execute(self, session_id: UUID, file_name: str, content: bytes, *, default_appl_ver_id: str | None = None,
                confirm_repeat: bool = False, is_synthetic: bool = False, profile: str = ImportProfile.EXECUTION.value) -> FixImportResult:
        file_hash = hashlib.sha256(content).hexdigest()
        with self._db.session() as s:
            if repo.find_import(s, session_id, file_hash) and not confirm_repeat:
                raise RepeatImport("This log was already imported in this session. Confirm to import it again.")
        result = self._parse(session_id, self._decode(content), default_appl_ver_id)
        counts = result.status_counts
        usable = {FixStatus.VALID, FixStatus.UNSUPPORTED_TYPE}
        duplicates = counts[FixStatus.DUPLICATE] + counts[FixStatus.REPLAY]
        file = {"source_format": SourceFormat.FIX.value, "profile": profile, "file_name": file_name, "file_hash": file_hash,
                "source_timezone": "UTC", "is_synthetic": is_synthetic}
        try:
            with self._db.session() as s:
                row = t.DataImport(
                    session_id=session_id, **file, status="COMPLETED",
                    accepted_count=sum(counts[x] for x in usable), duplicate_count=duplicates,
                    rejected_count=len(result.messages) - duplicates - sum(counts[x] for x in usable))
                s.add(row)
                s.flush()
                ids = {m.sequence_no: uuid4() for m in result.messages}
                s.execute(insert(t.RawFixMessage), [{
                    "raw_fix_id": ids[m.sequence_no], "import_id": row.import_id, "sequence_no": m.sequence_no, "raw_message": m.raw,
                    "message_hash": m.message_hash, "parsed_tags": {k: v for k, v in m.tags.items() if k not in PRIVATE_TAGS},
                    "msg_type": m.msg_type, "begin_string": m.get(8), "appl_ver_id": m.get(1128), "sender_comp_id": m.get(49),
                    "msg_seq_num": m.get(34), "poss_dup": m.poss_dup, "validation_status": m.status.value, "validation_reason": m.reason,
                } for m in result.messages])
                stored = {(r.root_cl_ord_id, r.order_time.date() if r.order_time else None)
                          for r in s.query(t.FixOrderLifecycle).where(t.FixOrderLifecycle.session_id == session_id)}
                for o in result.orders:
                    self._save_order(s, session_id, row.import_id, o, ids, stored, result)
                repo.audit(s, "user", "IMPORT_FIX", str(row.import_id), "COMPLETED", messages=len(result.messages), orders=len(result.orders))
                result.import_id = row.import_id
        except Exception:
            repo.record_failed_import(self._db, session_id, **file)
            raise
        return result

    @staticmethod
    def _save_order(s, session_id, import_id, o: OrderLifecycle, ids, stored, result: FixImportResult) -> None:
        if o.order_time and (o.root_cl_ord_id, o.order_time.date()) in stored:
            result.skipped_orders.append(o.root_cl_ord_id)
            if not o.executions:
                return
            lifecycle_id = None                             # New fills for an order that is already stored
        else:
            lifecycle_id = o.lifecycle_id
            s.add(t.FixOrderLifecycle(
                lifecycle_id=o.lifecycle_id, session_id=session_id, root_cl_ord_id=o.root_cl_ord_id, current_cl_ord_id=o.current_cl_ord_id,
                order_id=o.order_id, symbol=o.symbol, side=o.side.value if o.side else None, order_type=o.order_type, order_qty=o.order_qty,
                limit_price=o.limit_price, stop_price=o.stop_price, order_time=o.order_time, status=o.status.value, cum_qty=o.cum_qty,
                avg_price=o.avg_price, warnings=o.warnings))
            s.flush()
            if o.events:
                s.execute(insert(t.FixOrderEvent), [{
                    "lifecycle_id": o.lifecycle_id, "raw_fix_id": ids[e.sequence_no], "event_type": e.event_type,
                    "resulting_status": e.resulting_status.value, "event_time": e.event_time} for e in o.events])
        repo.add_executions(s, session_id, import_id, [(e, None, lifecycle_id) for e in o.executions])
