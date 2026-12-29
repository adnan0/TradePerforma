"""The trade blotter: every trade of a session, from tickets and from files, and the original data behind each one."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import and_, or_, select

from trade_performer.domain import fix_tags as tags
from trade_performer.domain.algorithms import ALGORITHMS, NAME, PARAMETERS, PARTICIPATION_RATE, Kind, Setting
from trade_performer.domain.enums import ExecutionType, SourceFormat
from trade_performer.domain.models import Fill, Trade
from trade_performer.domain.policies.validation import CANONICAL_FIELDS
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.domain.services.trade_builder import build_trades
from trade_performer.infrastructure.ingestion.fix_parser import SOH, parse_utc
from trade_performer.infrastructure.ingestion.fix_writer import fix_value
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database

from .import_fix import PRIVATE_TAGS
from .trade_ticket import TICKET

UNMATCHED = "UNMATCHED"
COLUMN_ORDER = {name: i for i, name in enumerate(CANONICAL_FIELDS)}


@dataclass(frozen=True, slots=True)
class OrderAlgorithm:
    """The algorithm that worked an order, and its settings with the labels of the ticket. Times are in UTC."""
    name: str
    settings: tuple[tuple[str, str | datetime], ...]


@dataclass(frozen=True, slots=True)
class BlotterRow:
    """A trade, or a sell that has no open position in the data."""
    trade: Trade | None
    fills: tuple[Fill, ...]
    imports: tuple[t.DataImport, ...]                   # The tickets and files that the fills come from
    algorithms: tuple[OrderAlgorithm | None, ...]       # For each fill, if it is algorithmic and the source names a known algorithm

    @property
    def key(self) -> str:
        """The fill that opened the trade. It stays the same when the blotter is built again; a trade_id does not."""
        return str(self.fills[0].execution.execution_id)

    @property
    def status(self) -> str:
        return self.trade.status.value if self.trade else UNMATCHED

    @property
    def last_at(self) -> datetime:
        return max(f.execution.executed_at for f in self.fills)

    @property
    def sources(self) -> tuple[str, ...]:
        return tuple(sorted({i.file_name for i in self.imports}))

    @property
    def tickets(self) -> list[t.DataImport]:
        return [i for i in self.imports if i.profile == TICKET]


@dataclass(frozen=True, slots=True)
class Record:
    """A FIX message or a line of a file, as it came in."""
    title: str
    at: datetime | None
    fields: list[dict[str, str]]


def read_algorithm(message: Mapping[str, str]) -> OrderAlgorithm | None:
    """What the tags of an order say. Nothing when only the sender knows what its code for the algorithm means."""
    code, own, text = message["847"], tags.is_own(message.get("49"), message.get("56")), message.get("848")
    name = tags.meaning("847", code, own)
    if not name:
        return None
    known, named = ALGORITHMS[code].settings, {}
    if own and text:                                        # Split only in front of a known name, because a text that was typed can contain anything
        named = dict(x.split("=", 1) for x in re.split(rf"; (?=(?:{'|'.join(s.name for s in known)})=)", text) if x.startswith(tuple(f"{s.name}=" for s in known)))
    values = [(s, named.get(s.name) if s.tag == PARAMETERS else message.get(str(s.tag))) for s in known if s is not NAME]
    found = [(s.label, _as_typed(s, value)) for s, value in values if value]
    return OrderAlgorithm(named.get(NAME.name) or name, tuple(found if named or not text else [*found, ("Settings", text)]))


def _as_typed(s: Setting, value: str) -> str | datetime:
    if s.kind is Kind.TIME:
        return parse_utc(value) or value
    try:
        return fix_value(Decimal(value) * 100) if s.tag == PARTICIPATION_RATE else value
    except InvalidOperation:
        return value


def explain_message(raw: str) -> list[dict[str, str]]:
    """The tags of a FIX message in words, without those that can identify a person or an account."""
    wire = raw if SOH in raw else raw.replace("|", SOH)
    pairs = [(tag, value) for tag, _, value in (part.partition("=") for part in wire.strip(SOH).split(SOH))]
    first = dict(reversed(pairs))
    own = tags.is_own(first.get("49"), first.get("56"))
    return [{"Tag": tag, "Name": tags.tag_name(tag, own), "Value": value, "Meaning": tags.meaning(tag, value, own, first.get("847"))} for tag, value in pairs if tag not in PRIVATE_TAGS]


def message_title(raw: str) -> str:
    """For example `Execution report: Full or partial fill`."""
    said = {x["Tag"]: x["Meaning"] for x in reversed(explain_message(raw))}
    return ": ".join(x for x in (said.get("35"), said.get("150")) if x)


def _in_order(values: dict) -> list[tuple[str, object]]:
    """Known columns first, as a file usually has them, then the others by name. The database does not keep the order of the file."""
    return sorted(values.items(), key=lambda x: (COLUMN_ORDER.get(x[0].strip().lower(), len(COLUMN_ORDER)), x[0]))


class Blotter:
    def __init__(self, db: Database, clock: SessionClock):
        self._db, self._clock = db, clock

    def rows(self, session_id: UUID) -> list[BlotterRow]:
        """Every active fill is in one of the rows, so that no entry is out of sight. The latest comes first."""
        with self._db.session() as s:
            imports = {i.import_id: i for i in repo.list_imports(s, session_id)}
            executions, origin = repo.load_executions(s, session_id), repo.execution_origins(s, session_id)
            said = {}
            for order, message in repo.algorithm_messages(s, session_id):       # A report can repeat only the name, so the settings of the order stay
                before = said.get(order, {})
                said[order] = (before if before.get("847") == message["847"] else {}) | message
        algorithms = {order: read_algorithm(message) for order, message in said.items()}
        built = build_trades(self._clock.stamp(e) for e in executions)

        def row(trade: Trade | None, fills: tuple[Fill, ...]) -> BlotterRow:
            files, orders = zip(*(origin[f.execution.execution_id] for f in fills))
            return BlotterRow(trade, fills, tuple(imports[i] for i in dict.fromkeys(files)),
                              tuple(algorithms.get(o) if f.execution.execution_type is ExecutionType.ALGO else None for f, o in zip(fills, orders)))
        rows = [row(x, x.entries + x.exits) for x in built.trades] + [row(None, (f,)) for f in built.unmatched_sells]
        return sorted(rows, key=lambda r: r.last_at, reverse=True)

    def records(self, session_id: UUID, row: BlotterRow) -> list[Record]:
        """What the ticket, the file, or the broker's log said about these fills, in order of time."""
        e, m, event = t.ExecutionRow, t.RawFixMessage, t.FixOrderEvent
        with self._db.session() as s:
            fills = s.scalars(select(e).where(e.session_id == session_id, e.execution_id.in_({f.execution.execution_id for f in row.fills}))).all()
            at = {f.record_id: f.executed_at for f in sorted(fills, key=lambda f: f.executed_at, reverse=True)}
            lines = s.scalars(select(t.ImportRecord).where(t.ImportRecord.record_id.in_({f.record_id for f in fills if f.record_id}))).all()
            orders = select(event.raw_fix_id).where(event.lifecycle_id.in_({f.lifecycle_id for f in fills if f.lifecycle_id}))
            fix_logs = {i.import_id for i in row.imports if i.source_format == SourceFormat.FIX.value}
            late = [and_(m.import_id == f.import_id, m.parsed_tags["17"].astext == f.exec_id) for f in fills
                    if f.import_id in fix_logs and f.lifecycle_id is None]                     # A later fill of an order that an earlier log had already
            messages = s.scalars(select(m).where(or_(m.raw_fix_id.in_(orders), *late)).order_by(m.import_id, m.sequence_no)).all()
        found = [Record(message_title(x.raw_message), parse_utc(x.parsed_tags.get("60")) or parse_utc(x.parsed_tags.get("52")), explain_message(x.raw_message))
                 for x in messages]
        found += [Record(f"Row {x.source_position}", at[x.record_id], [{"Column": k, "Value": "" if v is None else str(v)} for k, v in _in_order(x.original_values)])
                  for x in lines]
        return sorted(found, key=lambda r: (r.at is None, r.at))
