"""Reads and writes for the core tables. Each function works inside the caller's transaction."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from trade_performer.application.errors import WrongSession
from trade_performer.application.ports.market_data import BarRequest, MarketDataResult, MarketDataSource, Span
from trade_performer.domain.enums import ExecutionState, ExecutionType, MarketSession, Side
from trade_performer.domain.models import Bar, Execution

from . import tables as t
from .database import Database

SHARED = ("execution_id", "exec_id", "exec_ref_id", "pair_id", "symbol", "source_symbol", "sell_may_open_short", "quantity", "price",
          "executed_at", "trade_date", "fees", "broker", "strategy_id", "trader", "order_id", "order_time", "limit_price",
          "planned_stop_price", "planned_target_price")
ENUMS = {"side": Side, "market_session": MarketSession, "execution_type": ExecutionType, "state": ExecutionState}


def jsonable(value: Any) -> Any:
    """Decimals, dates, and UUIDs become text so that JSONB keeps exact values."""
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    if isinstance(value, Enum):
        return value.value
    return str(value) if isinstance(value, (Decimal, UUID, date, datetime)) else value


# ---- sessions
def ensure_user(s: Session, name: str, role: str) -> t.User:
    find = select(t.User).where(t.User.display_name == name)
    user = s.scalar(find)
    if user is None:            # Another window may be creating this user right now: wait for it, then look again
        s.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
        user = s.scalar(find)
    if user is None:
        user = t.User(display_name=name, role=role)
        s.add(user)
        s.flush()
    user.role = role
    return user


def create_session(s: Session, user_id: UUID, name: str, is_practice: bool = False) -> t.AnalysisSession:
    row = t.AnalysisSession(user_id=user_id, name=name, is_practice=is_practice)
    s.add(row)
    s.flush()
    return row


def list_sessions(s: Session, user_id: UUID) -> list[t.AnalysisSession]:
    return list(s.scalars(select(t.AnalysisSession).where(t.AnalysisSession.user_id == user_id).order_by(t.AnalysisSession.created_at.desc())))


def delete_session(s: Session, user_id: UUID, session_id: UUID) -> None:
    """Remove a session with its imports, raw records, fills, runs, results, and conversations (SRS Section 7.4). The database removes linked rows."""
    done = s.execute(delete(t.AnalysisSession).where(t.AnalysisSession.session_id == session_id, t.AnalysisSession.user_id == user_id))
    if not done.rowcount:
        raise WrongSession("This session does not exist or belongs to someone else.")
    audit(s, "user", "DELETE_SESSION", str(session_id), "COMPLETED")


def bulk_insert(s: Session, model: type[t.Base], rows: Sequence[Mapping[str, Any]]) -> None:
    """Add many rows with COPY, inside the current transaction. Every row must have the same keys as the first one."""
    if not rows:
        return
    columns = {c.name: c for c in model.__table__.columns}
    given = list(rows[0])
    keys = [c.name for c in model.__table__.primary_key if c.name not in given and c.default is not None]     # Generated here, as the ORM does
    is_json = [isinstance(columns[k].type, JSONB) for k in given]
    s.flush()
    names = ", ".join(f'"{k}"' for k in (*keys, *given))
    with s.connection().connection.cursor() as cursor, cursor.copy(f'COPY "{model.__tablename__}" ({names}) FROM STDIN') as copy:
        for row in rows:
            copy.write_row([*(uuid4() for _ in keys), *(Jsonb(row[k]) if j and row[k] is not None else row[k] for k, j in zip(given, is_json))])


# ---- imports and executions
def find_import(s: Session, session_id: UUID, file_hash: str) -> t.DataImport | None:
    """The earlier import of the same file. A failed one stored nothing, so it does not count."""
    return s.scalar(select(t.DataImport).where(t.DataImport.session_id == session_id, t.DataImport.file_hash == file_hash,
                                               t.DataImport.status != "FAILED").limit(1))


def record_failed_import(db: Database, session_id: UUID, **details: Any) -> None:
    """The import itself was undone. This leaves a line in the history that says so."""
    with db.session() as s:
        row = t.DataImport(session_id=session_id, status="FAILED", accepted_count=0, rejected_count=0, duplicate_count=0, **details)
        s.add(row)
        s.flush()
        audit(s, "user", "IMPORT", str(row.import_id), "FAILED")


def list_imports(s: Session, session_id: UUID) -> list[t.DataImport]:
    return list(s.scalars(select(t.DataImport).where(t.DataImport.session_id == session_id).order_by(t.DataImport.created_at.desc())))


def add_executions(s: Session, session_id: UUID, import_id: UUID, items: Iterable[tuple[Execution, UUID | None, UUID | None]]) -> None:
    rows = [{**{k: getattr(e, k) for k in SHARED}, **{k: getattr(e, k).value for k in ENUMS}, "session_id": session_id,
             "import_id": import_id, "record_id": record_id, "lifecycle_id": lifecycle_id} for e, record_id, lifecycle_id in items]
    bulk_insert(s, t.ExecutionRow, rows)


def load_executions(s: Session, session_id: UUID, import_ids: Sequence[UUID] | None = None, active_only: bool = True) -> list[Execution]:
    q = select(t.ExecutionRow).where(t.ExecutionRow.session_id == session_id).order_by(t.ExecutionRow.executed_at, t.ExecutionRow.execution_id)
    if import_ids is not None:
        q = q.where(t.ExecutionRow.import_id.in_(import_ids))
    if active_only:
        q = q.where(t.ExecutionRow.state == ExecutionState.ACTIVE.value)
    return [Execution(**{k: getattr(r, k) for k in SHARED}, **{k: kind(getattr(r, k)) for k, kind in ENUMS.items()}) for r in s.scalars(q)]


def execution_origins(s: Session, session_id: UUID) -> dict[UUID, tuple[UUID, UUID | None]]:
    """The import that each fill of the session came with, and its order when the import was a FIX log."""
    e = t.ExecutionRow
    return {i: (import_id, order_id) for i, import_id, order_id in s.execute(select(e.execution_id, e.import_id, e.lifecycle_id).where(e.session_id == session_id))}


def algorithm_messages(s: Session, session_id: UUID) -> list[tuple[UUID, dict[str, str]]]:
    """The tags of every FIX message that names an algorithm (847), each with its order, in the sequence of the log."""
    m, event, order = t.RawFixMessage, t.FixOrderEvent, t.FixOrderLifecycle
    return s.execute(select(event.lifecycle_id, m.parsed_tags).join(m, m.raw_fix_id == event.raw_fix_id).join(order, order.lifecycle_id == event.lifecycle_id)
                     .where(order.session_id == session_id, m.parsed_tags.has_key("847")).order_by(m.import_id, m.sequence_no)).all()


# ---- runs
def get_run(s: Session, run_id: UUID, session_id: UUID) -> t.AnalysisRun:
    run = s.get(t.AnalysisRun, run_id)
    if run is None or run.session_id != session_id:
        raise WrongSession("This analysis run does not belong to the current session.")
    return run


def list_runs(s: Session, session_id: UUID) -> list[t.AnalysisRun]:
    return list(s.scalars(select(t.AnalysisRun).where(t.AnalysisRun.session_id == session_id).order_by(t.AnalysisRun.started_at.desc())))


# ---- audit
def audit(s: Session, actor: str, action: str, target: str, outcome: str, **details: Any) -> None:
    s.add(t.AuditEvent(actor=actor, action=action, target=target, outcome=outcome, details=jsonable(details)))


class SqlBarCache:
    """Stored provider results. Each save and lookup is its own transaction, so a failed run keeps what it downloaded."""

    def __init__(self, db: Database):
        self._db = db

    def find(self, source: MarketDataSource, request: BarRequest, only: Span | None = None) -> MarketDataResult | None:
        r, b = t.MarketDataReference, t.MarketBar
        first, last = only or (request.start, request.end)
        with self._db.session() as s:
            ref = s.scalar(select(r).where(
                r.provider == source.provider, r.dataset == source.dataset, r.symbol == request.symbol, r.interval == request.interval.value,
                r.requested_start <= request.start, r.requested_end >= request.end).order_by(r.retrieved_at.desc()).limit(1))
            if ref is None:
                return None
            rows = s.execute(select(b.bar_start, b.open, b.high, b.low, b.close, b.volume).where(
                b.reference_id == ref.reference_id, b.bar_start >= max(first, request.start), b.bar_start < min(last, request.end)).order_by(b.bar_start))
            bars = [Bar(*row) for row in rows]
            return MarketDataResult(ref.symbol, request.interval, ref.provider, ref.dataset, ref.schema, ref.adjustment_mode, ref.coverage_label,
                                    ref.display_allowed, request.start, request.end, bars, ref.retrieved_at, tuple(ref.warnings), ref.reference_id)

    def save(self, result: MarketDataResult) -> MarketDataResult:
        # A range that has not finished yet would be incomplete if it were reused later.
        if result.requested_end > datetime.now(UTC) or not result.bars:
            stored_end = result.bars[-1].start if result.bars else result.requested_start
        else:
            stored_end = result.requested_end
        result.reference_id = uuid4()
        with self._db.session() as s:
            old = s.scalar(select(t.MarketDataReference).where(
                t.MarketDataReference.provider == result.provider, t.MarketDataReference.dataset == result.dataset,
                t.MarketDataReference.symbol == result.symbol, t.MarketDataReference.interval == result.interval.value,
                t.MarketDataReference.requested_start == result.requested_start, t.MarketDataReference.requested_end == stored_end,
                t.MarketDataReference.adjustment_mode == result.adjustment_mode))
            if old is not None:
                result.reference_id = old.reference_id
                return result
            s.add(t.MarketDataReference(
                reference_id=result.reference_id, provider=result.provider, dataset=result.dataset, schema=result.schema, symbol=result.symbol,
                interval=result.interval.value, requested_start=result.requested_start, requested_end=stored_end,
                returned_start=result.bars[0].start, returned_end=result.bars[-1].start, adjustment_mode=result.adjustment_mode,
                coverage_label=result.coverage_label, display_allowed=result.display_allowed, retrieved_at=result.retrieved_at,
                warnings=list(result.warnings)))
            s.flush()
            bulk_insert(s, t.MarketBar, [
                {"reference_id": result.reference_id, "bar_start": b.start, "open": b.open, "high": b.high, "low": b.low, "close": b.close,
                 "volume": b.volume} for b in result.bars])
        return result
