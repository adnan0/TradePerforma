"""Enter a trade by hand. A ticket is written as FIX 4.4 messages and goes through the same import as the log of a broker,
so there is only one way in which fills are checked, stored, and traced back."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from itertools import count
from uuid import UUID, uuid4

from trade_performer.domain import fix_tags as tags
from trade_performer.domain.algorithms import ALGORITHMS, PARAMETERS, PARTICIPATION_RATE, Kind
from trade_performer.domain.enums import FixStatus, ImportProfile, Side
from trade_performer.domain.models import Execution, FieldError
from trade_performer.domain.policies.validation import RowRules, read_time, validate_row
from trade_performer.domain.services.fix_writer import fix_message, fix_value, is_safe
from trade_performer.domain.symbols import canonical_symbol

from ..errors import ImportRejected, RepeatImport
from ..ports.trades import TradeStore
from .import_fix import ImportFix

TICKET, TICKET_NAME = "TICKET", "Trade ticket"          # Stored as profile and file name. The profile of a file is a member of ImportProfile
MARKET, LIMIT, STOP, STOP_LIMIT = "1", "2", "3", "4"    # OrdType (40)
SIDES = {Side.BUY: "1", Side.SELL: "2", Side.SELL_SHORT: "5"}
LABELS = {"symbol": "Symbol", "quantity": "Quantity", "price": "Fill price", "executed_at": "Fill time", "order_time": "Order time", "limit_price": "Limit price",
          "fees": "Fees", "planned_stop_price": "Planned stop", "planned_target_price": "Planned target"}
SHARED = {"symbol", "quantity", "planned_stop_price", "planned_target_price"}       # The same for both orders, so a problem is reported once
DELETED = "CHANGED_DATA: A trade ticket that this run used was deleted afterwards. The figures still include it."


@dataclass(frozen=True, slots=True)
class Leg:
    """One filled order. Times are in the time zone of the screens, as they were typed."""
    price: Decimal | None = None
    filled_at: datetime | None = None
    order_type: str = MARKET
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    order_time: datetime | None = None                  # Unknown is allowed, but then there is no slippage
    fees: Decimal | None = None                         # None means unknown, never zero
    exec_id: str = ""
    algorithm: str | None = None                        # TargetStrategy (847), a key of ALGORITHMS. None means a manual order
    settings: Mapping[str, object] = field(default_factory=dict)       # Of the algorithm, by name. What is missing is unknown


@dataclass(frozen=True, slots=True)
class Ticket:
    symbol: str
    side: Side
    quantity: Decimal | None
    entry: Leg
    exit: Leg | None = None                             # Set when the position is already closed
    broker: str = ""
    strategy: str = ""
    planned_stop: Decimal | None = None
    planned_target: Decimal | None = None
    reference: str = field(default_factory=lambda: f"TP{uuid4().hex[:12].upper()}")

    @property
    def orders(self) -> list[tuple[Side, Leg]]:
        closing = Side.BUY if self.side is Side.SELL_SHORT else Side.SELL
        return [(self.side, self.entry)] + ([(closing, self.exit)] if self.exit else [])


class TradeTickets:
    def __init__(self, store: TradeStore, import_fix: ImportFix, timezone: str, now: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self._store, self._import, self._timezone, self._now = store, import_fix, timezone, now

    def check(self, ticket: Ticket) -> list[str]:
        """What has to be corrected before the ticket can be saved."""
        return self._read(ticket)[1]

    def messages(self, ticket: Ticket) -> list[str]:
        """The FIX messages of a ticket that has no problems."""
        return self._write(ticket, self._read(ticket)[0])

    def draft(self, ticket: Ticket) -> list[str]:
        """The messages as far as the ticket is filled in, for the screen while a person still types. What is missing or wrong is left out. They are never stored."""
        fills, problems = self._read(ticket)
        if not problems:
            return self._write(ticket, fills)
        typed = [ticket.broker, ticket.strategy, *(x for _, leg in ticket.orders for x in (leg.exec_id, *leg.settings.values()) if isinstance(x, str))]
        if not all(map(is_safe, typed)):                    # Such a text could look like another tag
            return []
        return self._write(ticket, [self._sketch(ticket, side, leg, closing=number == 1) for number, (side, leg) in enumerate(ticket.orders)])

    def save(self, session_id: UUID, ticket: Ticket, *, confirm_repeat: bool = False) -> UUID:
        """Store the ticket and return the ID of its opening fill."""
        fills, problems = self._read(ticket)
        if problems:
            raise ImportRejected(". ".join(problems) + ".")
        stored = {_same(e) for e in self._store.fills(session_id)}
        repeat = next((e for e in fills if _same(e) in stored), None)
        if repeat and not confirm_repeat:
            raise RepeatImport(f"The blotter already has a fill with the same symbol, side, quantity, price, time, and broker: "
                               f"{repeat.symbol}, {repeat.quantity:f} at {repeat.price:f}.")
        content = "\n".join(self._write(ticket, fills)).encode()
        planned = self._import.preview(session_id, content)
        if planned.warnings:
            raise ImportRejected("The blotter already has a fill with this execution ID from the same broker and day, so it would be counted twice.")
        if set(planned.status_counts) != {FixStatus.VALID} or sum(len(o.executions) for o in planned.orders) != len(fills):
            raise ImportRejected("The ticket could not be written as FIX messages. Use plain text for the broker, the strategy, and the algorithm settings.")
        done = self._import.execute(session_id, TICKET_NAME, content, profile=TICKET)
        return min((e for o in done.orders for e in o.executions), key=lambda e: e.executed_at).execution_id      # Orders are sorted by order time

    def delete(self, session_id: UUID, import_id: UUID) -> None:
        """Remove a ticket with its messages and fills. Earlier runs keep their figures and get a notice."""
        self._store.delete_ticket(session_id, import_id, TICKET, DELETED)

    # ---- checks
    def _read(self, x: Ticket) -> tuple[list[Execution], list[str]]:
        fills, problems = [], []
        for name, text in (("Broker", x.broker), ("Strategy", x.strategy), *(("Execution ID", leg.exec_id) for _, leg in x.orders)):
            problems += _check_text(name, text, 64)
        if x.side is Side.SELL and x.exit:
            problems.append("A sell closes a position, so it cannot have a closing order of its own")
        for number, (side, leg) in enumerate(x.orders):
            fill, found = self._read_order(x, side, leg, closing=number == 1)
            problems += [f"Closing order: {p}" for p in found] if number else found
            fills += [fill] if fill else []
        if len(fills) == 2 and fills[1].executed_at <= fills[0].executed_at:
            problems.append("The closing order must be filled after the opening order")
        return fills, list(dict.fromkeys(problems))

    def _check_row(self, x: Ticket, side: Side, leg: Leg, closing: bool) -> tuple[list[Execution], list[FieldError]]:
        """The same rules as for a row of a file."""
        limit = leg.limit_price if leg.order_type in (LIMIT, STOP_LIMIT) else None
        values = {"symbol": x.symbol, "side": side.value, "quantity": x.quantity, "price": leg.price, "executed_at": leg.filled_at, "order_time": leg.order_time,
                  "limit_price": limit, "fees": leg.fees, "broker": x.broker, "strategy_id": x.strategy}
        if not closing:
            values |= {"planned_stop_price": x.planned_stop, "planned_target_price": x.planned_target}
        return validate_row({k: str(v) for k, v in values.items() if v is not None}, RowRules(ImportProfile.EXECUTION, self._timezone))

    def _sketch(self, x: Ticket, side: Side, leg: Leg, closing: bool) -> Execution:
        """An order with the entries that are in order so far. The others are None, although a stored fill always has them."""
        found, errors = self._check_row(x, side, leg, closing)
        if found:
            return found[0]
        wrong = {e.field for e in errors}
        values = {"quantity": x.quantity, "price": leg.price, "limit_price": leg.limit_price if leg.order_type in (LIMIT, STOP_LIMIT) else None, "fees": leg.fees,
                  **({} if closing else {"planned_stop_price": x.planned_stop, "planned_target_price": x.planned_target})}
        times = {name: read_time(name, value, self._timezone)[0] for name, value in (("executed_at", leg.filled_at), ("order_time", leg.order_time)) if value and name not in wrong}
        blank = Execution(None if "symbol" in wrong else canonical_symbol(x.symbol.strip().upper()), side, None, None, None, strategy_id=x.strategy.strip() or None)
        return replace(blank, **{k: v for k, v in values.items() if k not in wrong}, **times)

    def _read_order(self, x: Ticket, side: Side, leg: Leg, closing: bool) -> tuple[Execution | None, list[str]]:
        """The rules for a row of a file, and those that only a ticket can check."""
        limit = leg.limit_price if leg.order_type in (LIMIT, STOP_LIMIT) else None
        found, errors = self._check_row(x, side, leg, closing)
        problems = [_in_words(e) for e in errors if not (closing and e.field in SHARED)]
        if limit is None and leg.order_type in (LIMIT, STOP_LIMIT):
            problems.append("Limit price is required for this order type")
        if leg.order_type in (STOP, STOP_LIMIT) and not (leg.stop_price and leg.stop_price > 0):
            problems.append("Stop price is required for this order type")
        if limit and leg.price and side.sign * (leg.price - limit) > 0:
            problems.append(f"A limit order to {'buy cannot be filled above' if side is Side.BUY else 'sell cannot be filled below'} its limit price")
        fill = found[0] if found else None
        if fill and fill.executed_at > self._now():
            problems.append("Fill time is in the future")
        if fill and fill.order_time and fill.order_time > fill.executed_at:
            problems.append("The order time is after the fill time")
        settings, found = self._read_settings(x, leg)
        problems += found
        if fill and settings.get("StartTime") and fill.executed_at < settings["StartTime"]:
            problems.append("Fill time is before the start time of the algorithm")
        if fill and fill.order_time and settings.get("EndTime") and settings["EndTime"] <= fill.order_time:
            problems.append("End time of the algorithm must be after the order time")
        return fill, problems

    def _read_settings(self, x: Ticket, leg: Leg) -> tuple[dict[str, object], list[str]]:
        """The settings that the algorithm of this order has, with times in UTC, and what has to be corrected in them."""
        values, problems = {}, []
        for s in ALGORITHMS[leg.algorithm].settings if leg.algorithm else ():
            value = leg.settings.get(s.name)
            if value in (None, ""):
                problems += [f"{s.label} is required for this algorithm"] if s.required else []
                continue
            if s.kind is Kind.TIME:
                if leg.filled_at is None:                   # Without a day there is no time. The missing fill time is reported already
                    continue
                value, errors = read_time(s.label, datetime.combine(leg.filled_at, value), self._timezone)
                problems += [e.reason for e in errors]
            elif s.kind is Kind.TEXT:
                problems += _check_text(s.label, value, 200)
            elif s.kind is Kind.PERCENT and not 0 < value <= 100:
                problems.append(f"{s.label} must be above 0 and at most 100")
            elif s.kind is Kind.SHARES and not 0 < value <= (x.quantity or value):
                problems.append(f"{s.label} must be above 0 and at most the quantity of the order")
            elif s.kind is Kind.MINUTES and value <= 0:
                problems.append(f"{s.label} must be above 0")
            values[s.name] = value
        start, end, lowest, target, highest = (values.get(k) for k in ("StartTime", "EndTime", "MinPercent", "TargetPercent", "MaxPercent"))
        if start and end and end <= start:
            problems.append("End time must be after the start time")
        if target and lowest and lowest > target:
            problems.append("Min % of volume cannot be above the target")
        if target and highest and highest < target:
            problems.append("Max % of volume cannot be below the target")
        return values, problems

    # ---- FIX
    def _write(self, x: Ticket, fills: list[Execution]) -> list[str]:
        """For each order a New Order Single (D) and an Execution Report (8). Without an order time there is no order message, because its
        TransactTime would have to be invented. The report then describes the order."""
        broker, now, sent, received = x.broker.strip() or tags.NO_BROKER, self._now(), count(1), count(1)
        out = []
        for number, (e, (_, leg)) in enumerate(zip(fills, x.orders), 1):
            order_id, stop = f"{x.reference}-{number}", leg.stop_price if leg.order_type in (STOP, STOP_LIMIT) else None
            instrument = (55, e.symbol), (460, 5), (54, SIDES[e.side]), (38, e.quantity), (40, leg.order_type), (44, e.limit_price), (99, stop), (15, "USD")
            handling = _handling(leg, self._read_settings(x, leg)[0])
            own = (tags.STRATEGY, e.strategy_id), (tags.PLANNED_STOP, e.planned_stop_price), (tags.PLANNED_TARGET, e.planned_target_price)
            if e.order_time:
                out.append(fix_message((35, "D"), (49, tags.APP_ID), (56, broker), (34, next(sent)), (52, now), (11, order_id), *instrument, *handling,
                                       (60, e.order_time), *own))
            out.append(fix_message(
                (35, 8), (49, broker), (56, tags.APP_ID), (34, next(received)), (52, now), (37, order_id), (11, order_id), (17, leg.exec_id.strip() or f"{order_id}-F"),
                (150, "F"), (39, 2), *instrument, *handling, (32, e.quantity), (31, e.price), (14, e.quantity), (151, 0), (6, e.price), (60, e.executed_at),
                (12, e.fees), (13, None if e.fees is None else 3), *own))
        return out


def _check_text(name: str, text: str, longest: int) -> list[str]:
    return [] if is_safe(text) and len(text) <= longest else [f"{name} must be one line of at most {longest} characters, without the character |"]


def _handling(leg: Leg, settings: Mapping[str, object]) -> list[tuple[int, object]]:
    """Who worked the order (21), and the algorithm (847) with its settings. What FIX has no tag for stands together in tag 848."""
    if leg.algorithm is None:
        return [(21, 3)]
    given = [(s, settings[s.name]) for s in ALGORITHMS[leg.algorithm].settings if s.name in settings]
    together = "; ".join(f"{s.name}={fix_value(value)}" for s, value in given if s.tag == PARAMETERS)
    return [(21, 1), (847, leg.algorithm), (848, together), *((s.tag, value / 100 if s.tag == PARTICIPATION_RATE else value) for s, value in given if s.tag != PARAMETERS)]


def _in_words(e: FieldError) -> str:
    """The reason, with the name that the field has on the ticket."""
    text = e.reason.replace("execution time", "fill time")
    return LABELS[e.field] + text.removeprefix(e.field) if text.startswith(e.field) else text


def _same(e: Execution) -> tuple:
    return e.symbol, e.side, e.quantity, e.price, e.executed_at, e.broker
