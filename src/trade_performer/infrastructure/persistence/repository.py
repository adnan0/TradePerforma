"""Reads and writes for the core tables. Each function works inside the caller's transaction."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import fields
from datetime import UTC, datetime
from operator import attrgetter
from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import ARRAY, DateTime, Text, Uuid, cast, delete, func, select, text, true
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import Session

from trade_performer.application.errors import WrongSession
from trade_performer.application.jsonable import jsonable
from trade_performer.application.ports.market_data import BarRequest, MarketDataResult, MarketDataSource, Span
from trade_performer.application.ports.runs import StoredRun
from trade_performer.application.ports.trades import ImportInfo
from trade_performer.domain.enums import ExecutionState, ExecutionType, MarketSession, Side
from trade_performer.domain.fix_tags import WAITING_TYPES
from trade_performer.domain.models import Bar, Execution

from . import tables as t
from .database import Database

SHARED = ("execution_id", "exec_id", "exec_ref_id", "pair_id", "symbol", "source_symbol", "sell_may_open_short", "quantity", "price",
          "executed_at", "trade_date", "fees", "broker", "strategy_id", "trader", "order_id", "order_time", "limit_price",
          "planned_stop_price", "planned_target_price")
ENUMS = {"side": Side, "market_session": MarketSession, "execution_type": ExecutionType, "state": ExecutionState}


# ---- data classes of the application, whose fields have the names of the columns
def read[T](s: Session, kind: type[T], table: type[t.Base], *conditions: Any, order_by: Sequence[Any] = ()) -> list[T]:
    """Only the columns that the data class has are read."""
    return [kind(*row) for row in s.execute(select(*(getattr(table, f.name) for f in fields(kind))).where(*conditions).order_by(*order_by))]


def copied[T](kind: type[T], row: t.Base) -> T:
    return kind(**{f.name: getattr(row, f.name) for f in fields(kind)})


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
def list_imports(s: Session, session_id: UUID) -> list[ImportInfo]:
    return read(s, ImportInfo, t.DataImport, t.DataImport.session_id == session_id, order_by=(t.DataImport.created_at.desc(),))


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
    order = t.FixOrderLifecycle
    waiting = set(s.scalars(select(order.lifecycle_id).where(order.session_id == session_id, order.order_type.in_(WAITING_TYPES))))
    return [Execution(**{k: getattr(r, k) for k in SHARED}, **{k: kind(getattr(r, k)) for k, kind in ENUMS.items()}, waits=r.lifecycle_id in waiting) for r in s.scalars(q)]


def has_executions(s: Session, session_id: UUID, symbol: str) -> bool:
    e = t.ExecutionRow
    return s.scalar(select(e.execution_id).where(e.session_id == session_id, e.symbol == symbol, e.state == ExecutionState.ACTIVE.value).limit(1)) is not None


def execution_origins(s: Session, session_id: UUID) -> dict[UUID, tuple[UUID, UUID | None]]:
    """The import that each fill of the session came with, and its order when the import was a FIX log."""
    e = t.ExecutionRow
    return {i: (import_id, order_id) for i, import_id, order_id in s.execute(select(e.execution_id, e.import_id, e.lifecycle_id).where(e.session_id == session_id))}


def algorithm_messages(s: Session, session_id: UUID) -> list[tuple[UUID, dict[str, str]]]:
    """The tags of every FIX message that names an algorithm (847), each with its order, in the sequence of the log."""
    m, event, order = t.RawFixMessage, t.FixOrderEvent, t.FixOrderLifecycle
    found = s.execute(select(event.lifecycle_id, m.parsed_tags).join(m, m.raw_fix_id == event.raw_fix_id).join(order, order.lifecycle_id == event.lifecycle_id)
                      .where(order.session_id == session_id, m.parsed_tags.has_key("847")).order_by(m.import_id, m.sequence_no))
    return [(order_id, tags) for order_id, tags in found]


# ---- runs
def get_run(s: Session, run_id: UUID, session_id: UUID) -> StoredRun:
    found = read(s, StoredRun, t.AnalysisRun, t.AnalysisRun.run_id == run_id, t.AnalysisRun.session_id == session_id)
    if not found:
        raise WrongSession("This analysis run does not belong to the current session.")
    return found[0]


def list_runs(s: Session, session_id: UUID) -> list[StoredRun]:
    return read(s, StoredRun, t.AnalysisRun, t.AnalysisRun.session_id == session_id, order_by=(t.AnalysisRun.started_at.desc(),))


# ---- audit
def audit(s: Session, actor: str, action: str, target: str, outcome: str, **details: Any) -> None:
    s.add(t.AuditEvent(actor=actor, action=action, target=target, outcome=outcome, details=jsonable(details)))


def _as_table(**columns: tuple[Any, list]) -> Any:
    """Lists of values, each with its type, as a table for one question. Its column `n` counts the rows from 1."""
    return func.unnest(*(cast(values, ARRAY(kind)) for kind, values in columns.values())).table_valued(*columns, with_ordinality="n").render_derived()


class SqlBarCache:
    """Stored provider results. Each save and lookup is its own transaction, so a failed run keeps what it downloaded."""
    AT_ONCE = 200                           # Results whose bars are read with one question. More are not faster, and the answer needs more memory

    def __init__(self, db: Database):
        self._db = db

    def find(self, source: MarketDataSource, request: BarRequest, only: Span | None = None) -> MarketDataResult | None:
        return self.find_many(source, [(request, only)])[0]

    def find_many(self, source: MarketDataSource, wanted: Sequence[tuple[BarRequest, Span | None]]) -> list[MarketDataResult | None]:
        with self._db.session() as s:
            return [x for i in range(0, len(wanted), self.AT_ONCE) for x in self._find(s, source, wanted[i:i + self.AT_ONCE])]

    @staticmethod
    def _find(s: Session, source: MarketDataSource, wanted: Sequence[tuple[BarRequest, Span | None]]) -> list[MarketDataResult | None]:
        """One question for the stored results, the newest one for each request, and one for the bars of all of them."""
        r, b, requests = t.MarketDataReference, t.MarketBar, [request for request, _ in wanted]
        asked = _as_table(symbol=(Text, [x.symbol for x in requests]), interval=(Text, [x.interval.value for x in requests]),
                          first=(DateTime(True), [x.start for x in requests]), last=(DateTime(True), [x.end for x in requests]))
        newest = select(r).where(
            r.provider == source.provider, r.dataset == source.dataset, r.symbol == asked.c.symbol, r.interval == asked.c.interval,
            r.requested_start <= asked.c.first, r.requested_end >= asked.c.last).order_by(r.retrieved_at.desc()).limit(1).lateral()
        found = {x.n - 1: x for x in s.execute(select(asked.c.n, newest).join_from(asked, newest, true()))}
        if not found:
            return [None] * len(wanted)

        spans = [(max(only[0], x.start), min(only[1], x.end)) if only else (x.start, x.end) for x, only in wanted]
        parts = _as_table(reference_id=(Uuid, [x.reference_id for x in found.values()]),
                          first=(DateTime(True), [spans[i][0] for i in found]), last=(DateTime(True), [spans[i][1] for i in found]))
        of_part = select(b.bar_start, b.open, b.high, b.low, b.close, b.volume).where(
            b.reference_id == parts.c.reference_id, b.bar_start >= parts.c.first, b.bar_start < parts.c.last).order_by(b.bar_start).lateral()
        bars: list[list[Bar]] = [[] for _ in found]
        for n, *values in s.execute(select(parts.c.n, of_part).join_from(parts, of_part, true())):
            bars[n - 1].append(Bar(*values))
        out: list[MarketDataResult | None] = [None] * len(wanted)
        for (i, x), of_result in zip(found.items(), bars):
            of_result.sort(key=attrgetter("start"))             # They nearly always are in order, but the database does not promise it
            out[i] = MarketDataResult(x.symbol, requests[i].interval, x.provider, x.dataset, x.schema, x.adjustment_mode, x.coverage_label, x.display_allowed,
                                      requests[i].start, requests[i].end, of_result, x.retrieved_at, tuple(x.warnings), x.reference_id)
        return out

    def missing(self, source: MarketDataSource, requests: Sequence[BarRequest]) -> list[BarRequest]:
        """The requests that `find` has no answer for, looked up together."""
        if not requests:
            return []
        r, stored = t.MarketDataReference, defaultdict(set)
        with self._db.session() as s:
            for symbol, interval, *span in s.execute(select(r.symbol, r.interval, r.requested_start, r.requested_end).where(
                    r.provider == source.provider, r.dataset == source.dataset, r.symbol.in_({x.symbol for x in requests}),
                    r.requested_start <= max(x.start for x in requests), r.requested_end >= min(x.end for x in requests))):
                stored[symbol, interval].add(tuple(span))

        def is_stored(x: BarRequest) -> bool:
            spans = stored.get((x.symbol, x.interval.value), ())
            return (x.start, x.end) in spans or any(start <= x.start and end >= x.end for start, end in spans)
        return [x for x in requests if not is_stored(x)]

    def save(self, results: Sequence[MarketDataResult]) -> None:
        """All in one transaction. Two analyses can bring the same prices at the same moment: the first ones are kept, and both use them."""
        bars: list[dict[str, Any]] = []
        with self._db.session() as s:
            for x in sorted(results, key=lambda x: (x.symbol, x.interval.value, x.requested_start)):    # In one order, so that two of them never wait for each other
                # A range that has not finished yet would be incomplete if it were reused later.
                if x.requested_end > datetime.now(UTC) or not x.bars:
                    stored_end = x.bars[-1].start if x.bars else x.requested_start
                else:
                    stored_end = x.requested_end
                r = t.MarketDataReference
                new = s.scalar(insert(r).values(
                    reference_id=uuid4(), provider=x.provider, dataset=x.dataset, schema=x.schema, symbol=x.symbol, interval=x.interval.value,
                    requested_start=x.requested_start, requested_end=stored_end, returned_start=x.bars[0].start, returned_end=x.bars[-1].start,
                    adjustment_mode=x.adjustment_mode, coverage_label=x.coverage_label, display_allowed=x.display_allowed, retrieved_at=x.retrieved_at,
                    warnings=list(x.warnings)).on_conflict_do_nothing(constraint="uq_market_data_references_cache_key").returning(r.reference_id))
                x.reference_id = new or s.scalars(select(r.reference_id).where(
                    r.provider == x.provider, r.dataset == x.dataset, r.symbol == x.symbol, r.interval == x.interval.value,
                    r.requested_start == x.requested_start, r.requested_end == stored_end, r.adjustment_mode == x.adjustment_mode)).one()
                if new is None:
                    continue
                bars += ({"reference_id": x.reference_id, "bar_start": b.start, "open": b.open, "high": b.high, "low": b.low, "close": b.close, "volume": b.volume}
                         for b in x.bars)
            bulk_insert(s, t.MarketBar, bars)
