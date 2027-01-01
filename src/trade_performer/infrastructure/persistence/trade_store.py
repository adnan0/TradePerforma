"""The trades of a session in PostgreSQL: the adapter for the port `TradeStore`."""
from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import asdict
from datetime import date
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, insert, or_, select
from sqlalchemy.orm import Session

from trade_performer.application.errors import WrongSession
from trade_performer.application.ports.trades import (
    FileLine,
    ImportCounts,
    ImportInfo,
    NewFixLog,
    NewImport,
    NewRow,
    OriginalData,
    SessionTrades,
)
from trade_performer.domain.models import Execution
from trade_performer.domain.services.fix_lifecycle import OrderLifecycle

from . import repository as repo
from . import tables as t
from .database import Database


class SqlTradeStore:
    def __init__(self, db: Database):
        self._db = db

    # ---- reading
    def imports(self, session_id: UUID) -> list[ImportInfo]:
        with self._db.session() as s:
            return repo.list_imports(s, session_id)

    def find_import(self, session_id: UUID, file_hash: str) -> UUID | None:
        row = t.DataImport
        with self._db.session() as s:
            return s.scalar(select(row.import_id).where(row.session_id == session_id, row.file_hash == file_hash, row.status != "FAILED").limit(1))

    def fills(self, session_id: UUID, import_ids: Sequence[UUID] | None = None, active_only: bool = True) -> list[Execution]:
        with self._db.session() as s:
            return repo.load_executions(s, session_id, import_ids, active_only)

    def has_fills(self, session_id: UUID, symbol: str) -> bool:
        with self._db.session() as s:
            return repo.has_executions(s, session_id, symbol)

    def session_trades(self, session_id: UUID) -> SessionTrades:
        with self._db.session() as s:
            return SessionTrades(repo.list_imports(s, session_id), repo.load_executions(s, session_id), repo.execution_origins(s, session_id),
                                 repo.algorithm_messages(s, session_id))

    def original_data(self, session_id: UUID, fills: Collection[UUID], fix_logs: Collection[UUID]) -> OriginalData:
        e, m, event, record = t.ExecutionRow, t.RawFixMessage, t.FixOrderEvent, t.ImportRecord
        with self._db.session() as s:
            rows = s.scalars(select(e).where(e.session_id == session_id, e.execution_id.in_(fills))).all()
            at = {x.record_id: x.executed_at for x in sorted(rows, key=lambda x: x.executed_at, reverse=True)}
            lines = s.scalars(select(record).where(record.record_id.in_({x.record_id for x in rows if x.record_id}))).all()
            orders = select(event.raw_fix_id).where(event.lifecycle_id.in_({x.lifecycle_id for x in rows if x.lifecycle_id}))
            late = [and_(m.import_id == x.import_id, m.parsed_tags["17"].astext == x.exec_id) for x in rows
                    if x.import_id in fix_logs and x.lifecycle_id is None]                     # A later fill of an order that an earlier log had already
            messages = s.execute(select(m.raw_message, m.parsed_tags).where(or_(m.raw_fix_id.in_(orders), *late)).order_by(m.import_id, m.sequence_no)).all()
        return OriginalData([(raw, tags) for raw, tags in messages], [FileLine(x.source_position, at[x.record_id], x.original_values) for x in lines])

    # ---- storing
    def save_rows(self, session_id: UUID, file: NewImport, counts: ImportCounts, status: str, rows: Sequence[NewRow]) -> UUID:
        records = [{"record_id": uuid4(), "source_position": x.position, "original_values": x.original, "status": x.status.value,
                    "errors": [asdict(e) for e in x.errors]} for x in rows]
        with self._db.session() as s:
            import_id = self._add_import(s, session_id, file, counts, status)
            repo.bulk_insert(s, t.ImportRecord, [{**r, "import_id": import_id} for r in records])
            repo.add_executions(s, session_id, import_id, [(e, r["record_id"], None) for x, r in zip(rows, records) for e in x.fills])
            repo.audit(s, "user", "IMPORT", str(import_id), status, accepted=counts.accepted, rejected=counts.rejected)
        return import_id

    def save_fix_log(self, session_id: UUID, file: NewImport, counts: ImportCounts, log: NewFixLog) -> tuple[UUID, list[str]]:
        order, skipped = t.FixOrderLifecycle, []
        with self._db.session() as s:
            import_id = self._add_import(s, session_id, file, counts, "COMPLETED")
            ids = {m.sequence_no: uuid4() for m in log.messages}
            s.execute(insert(t.RawFixMessage), [{
                "raw_fix_id": ids[m.sequence_no], "import_id": import_id, "sequence_no": m.sequence_no, "raw_message": m.raw,
                "message_hash": m.message_hash, "parsed_tags": {k: v for k, v in m.tags.items() if k not in log.private_tags},
                "msg_type": m.msg_type, "begin_string": m.get(8), "appl_ver_id": m.get(1128), "sender_comp_id": m.get(49),
                "msg_seq_num": m.get(34), "poss_dup": m.poss_dup, "validation_status": m.status.value, "validation_reason": m.reason,
            } for m in log.messages])
            stored = {(name, at.date() if at else None) for name, at in s.execute(select(order.root_cl_ord_id, order.order_time).where(order.session_id == session_id))}
            for o in log.orders:
                if not self._add_order(s, session_id, import_id, o, ids, stored):
                    skipped.append(o.root_cl_ord_id)
            repo.audit(s, "user", "IMPORT_FIX", str(import_id), "COMPLETED", messages=len(log.messages), orders=len(log.orders))
        return import_id, skipped

    def record_failure(self, session_id: UUID, file: NewImport) -> None:
        with self._db.session() as s:
            import_id = self._add_import(s, session_id, file, ImportCounts(0, 0, 0), "FAILED")
            repo.audit(s, "user", "IMPORT", str(import_id), "FAILED")

    def delete_ticket(self, session_id: UUID, import_id: UUID, profile: str, notice: str) -> None:
        with self._db.session() as s:
            row, e = s.get(t.DataImport, import_id), t.ExecutionRow
            if row is None or row.session_id != session_id or row.profile != profile:
                raise WrongSession("This trade ticket does not belong to the current session.")
            orders = select(e.lifecycle_id).where(e.import_id == import_id)
            s.execute(delete(t.FixOrderLifecycle).where(t.FixOrderLifecycle.lifecycle_id.in_(orders)))     # With its fills
            s.execute(delete(t.DataImport).where(t.DataImport.import_id == import_id))                    # With its messages
            for run in s.scalars(select(t.AnalysisRun).where(t.AnalysisRun.import_ids.contains([import_id]))):
                run.warnings = [*(w for w in run.warnings if w != notice), notice]
            repo.audit(s, "user", "DELETE_TICKET", str(import_id), "COMPLETED")

    @staticmethod
    def _add_import(s: Session, session_id: UUID, file: NewImport, counts: ImportCounts, status: str) -> UUID:
        row = t.DataImport(session_id=session_id, **asdict(file), status=status, accepted_count=counts.accepted, rejected_count=counts.rejected,
                           duplicate_count=counts.duplicates)
        s.add(row)
        s.flush()
        return row.import_id

    @staticmethod
    def _add_order(s: Session, session_id: UUID, import_id: UUID, o: OrderLifecycle, ids: dict[int, UUID], stored: set[tuple[str, date | None]]) -> bool:
        """False for an order that is already stored. Its new fills are added without it."""
        is_new = not (o.order_time and (o.root_cl_ord_id, o.order_time.date()) in stored)
        if is_new:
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
        repo.add_executions(s, session_id, import_id, [(e, None, o.lifecycle_id if is_new else None) for e in o.executions])
        return is_new
