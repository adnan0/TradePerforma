"""Rebuild orders and executions from parsed FIX messages (SRS FR-FIX-005 to FR-FIX-011)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Protocol
from uuid import UUID, uuid4

from ..enums import ExecutionState, ExecutionType, FixStatus, OrderStatus, Side
from ..fix_tags import APP_ID, NO_BROKER, PLANNED_STOP, PLANNED_TARGET, STRATEGY, is_own
from ..models import ZERO, Execution
from ..policies.validation import EQUITY_TYPES
from ..symbols import canonical_symbol
from .sessions import SessionClock

SIDES = {"1": Side.BUY, "2": Side.SELL, "5": Side.SELL_SHORT, "6": Side.SELL_SHORT}
AVG_TOLERANCE = Decimal("0.0001")
# FIX 4.2 reports cancels, corrections, and status through ExecTransType (20); later versions use ExecType (150).
STATUS_BY_EXEC_TYPE = {"0": OrderStatus.NEW, "3": OrderStatus.DONE_FOR_DAY, "4": OrderStatus.CANCELED,
                       "8": OrderStatus.REJECTED, "C": OrderStatus.EXPIRED}


class Message(Protocol):
    sequence_no: int
    status: FixStatus
    reason: str
    version: str | None

    def get(self, tag: int) -> str | None: ...


@dataclass(slots=True)
class OrderEvent:
    sequence_no: int
    event_type: str
    resulting_status: OrderStatus
    event_time: datetime | None


@dataclass(slots=True)
class OrderLifecycle:
    root_cl_ord_id: str
    symbol: str | None = None
    side: Side | None = None
    order_id: str | None = None
    current_cl_ord_id: str | None = None
    order_type: str | None = None
    order_qty: Decimal | None = None
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    order_time: datetime | None = None
    status: OrderStatus = OrderStatus.UNKNOWN
    kinds: set[ExecutionType] = field(default_factory=set)      # What the tags say: manual, algorithmic, nothing, or both
    strategy_id: str | None = None
    planned_stop_price: Decimal | None = None
    planned_target_price: Decimal | None = None
    executions: list[Execution] = field(default_factory=list)
    events: list[OrderEvent] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    lifecycle_id: UUID = field(default_factory=uuid4)

    @property
    def execution_type(self) -> ExecutionType:
        """Unknown when no tag says it, and also when the tags contradict each other."""
        return next(iter(self.kinds)) if len(self.kinds) == 1 else ExecutionType.UNKNOWN

    @property
    def active(self) -> list[Execution]:
        return [e for e in self.executions if e.state is ExecutionState.ACTIVE]

    @property
    def cum_qty(self) -> Decimal:
        return sum((e.quantity for e in self.active), ZERO)

    @property
    def avg_price(self) -> Decimal | None:
        return sum((e.value for e in self.active), ZERO) / self.cum_qty if self.cum_qty else None


@dataclass(slots=True)
class LifecycleResult:
    orders: list[OrderLifecycle] = field(default_factory=list)
    warnings: list[tuple[int, str, str]] = field(default_factory=list)      # (sequence, code, text)

    @property
    def executions(self) -> list[Execution]:
        return [e for o in self.orders for e in o.executions]


def _decimal(text: str | None) -> Decimal | None:
    try:
        value = Decimal(text) if text else None
    except InvalidOperation:
        return None
    return value if value is not None and value.is_finite() else None


def _kinds(m) -> set[ExecutionType]:
    """Manual or algorithmic, only where a tag says so. HandlInst 1 and 2 tell how the broker handles an order, not who made the decision."""
    restrictions, kinds = (m.get(529) or "").split(), set()
    if (m.get(847) or "0") != "0" or "E" in restrictions:
        kinds.add(ExecutionType.ALGO)
    if m.get(21) == "3" or "D" in restrictions:
        kinds.add(ExecutionType.MANUAL)
    return kinds


def _broker(m) -> str | None:
    return None if m.get(49) == NO_BROKER and m.get(56) == APP_ID else m.get(49)


class LifecycleReconstructor:
    def __init__(self, clock: SessionClock, known_exec_keys: set[tuple] | None = None):
        self.clock = clock
        self.result = LifecycleResult()
        self._known = known_exec_keys or set()              # (sender, exec_id, trade_date) already stored
        self._by_cl_ord_id: dict[tuple, OrderLifecycle] = {}
        self._by_order_id: dict[tuple, OrderLifecycle] = {}
        self._hashes: set[str] = set()
        self._sequences: set[tuple] = set()
        self._fills: dict[tuple, tuple[OrderLifecycle, int]] = {}

    def run(self, messages: Sequence) -> LifecycleResult:
        usable = [m for m in messages if m.status is FixStatus.VALID and self._first_copy(m)]
        for m in usable:
            if m.event_time is None:
                self._incomplete(m, "No usable TransactTime or SendingTime")
        usable = [m for m in usable if m.status is FixStatus.VALID]
        for m in sorted(usable, key=lambda m: (m.event_time, int(m.get(34) or 0), m.sequence_no)):
            {"D": self._new_order, "G": self._request, "F": self._request, "8": self._report}[m.get(35)](m)
        return self.result

    # ---- repeats, in the order given by the plan (Section 6.3)
    def _first_copy(self, m) -> bool:
        if m.message_hash in self._hashes:
            m.status, m.reason = FixStatus.DUPLICATE, "The same message appears earlier in this import"
            return False
        self._hashes.add(m.message_hash)
        original_time = (m.get(122) if m.poss_dup else None) or m.get(52) or ""
        key = (m.get(49), m.get(56), m.get(34), original_time[:8])
        if m.poss_dup:
            if m.get(34) and key in self._sequences:
                m.status, m.reason = FixStatus.REPLAY, "Replay of a message already read"
                return False
            self._warn(m, "REPLAY_WITHOUT_ORIGINAL", "Marked as a possible duplicate, but no earlier copy was found")
        self._sequences.add(key)
        return True

    # ---- message handlers
    def _new_order(self, m) -> None:
        cl_ord_id, side = m.get(11), SIDES.get(m.get(54) or "")
        if not (cl_ord_id and m.get(55) and side):
            return self._incomplete(m, "A new order needs ClOrdID, Symbol, and a supported Side")
        if not self._is_equity(m):
            return
        order = self._find(m) or self._register(m, OrderLifecycle(cl_ord_id, current_cl_ord_id=cl_ord_id))
        self._describe(order, m)
        order.order_time = m.event_time
        if order.status is OrderStatus.UNKNOWN:
            order.status = OrderStatus.PENDING_NEW
        self._event(order, m, "NEW_ORDER")

    def _request(self, m) -> None:
        """A replace or cancel request. State changes only when an Execution Report confirms it."""
        order = self._by_cl_ord_id.get(self._key(m, m.get(41)))
        if order is None:
            return self._warn(m, "UNKNOWN_REFERENCE", f"No order found for OrigClOrdID {m.get(41)}")
        self._by_cl_ord_id[self._key(m, m.get(11))] = order
        self._event(order, m, "REPLACE_REQUEST" if m.get(35) == "G" else "CANCEL_REQUEST")

    def _report(self, m) -> None:
        exec_type, trans = m.get(150), m.get(20) if m.version == "FIX42" else None
        if not (m.get(11) or m.get(37)):
            return self._incomplete(m, "An execution report needs ClOrdID or OrderID")
        if not self._is_equity(m):
            return
        order = self._find(m)
        if order is None:
            root = m.get(41) or m.get(11) or m.get(37)
            order = self._register(m, OrderLifecycle(root, current_cl_ord_id=m.get(11)))
            order.warnings.append("The log does not contain the original order")
        if m.get(37):
            order.order_id = m.get(37)
            self._by_order_id[self._party(m), m.get(37)] = order

        if exec_type == "I" or trans == "3":
            return self._event(order, m, "STATUS")
        if exec_type == "H" or trans == "1":
            return self._bust(order, m, None)
        if exec_type == "G" or trans == "2":
            return self._bust(order, m, "CORRECTED")
        if exec_type == "F" or (m.version == "FIX42" and exec_type in ("1", "2")):
            execution = self._fill(order, m)
            if execution is not None:
                order.executions.append(execution)
                self._after_fill(order, m)
                self._event(order, m, "FILL")
            return None
        if exec_type == "5":
            if m.get(11):
                order.current_cl_ord_id = m.get(11)
                self._by_cl_ord_id[self._key(m, m.get(11))] = order
            order.order_qty = _decimal(m.get(38)) or order.order_qty
            order.limit_price = _decimal(m.get(44)) or order.limit_price
            self._settle(order, OrderStatus.NEW)
            return self._event(order, m, "REPLACED")
        self._describe(order, m)
        if exec_type in STATUS_BY_EXEC_TYPE:
            status = STATUS_BY_EXEC_TYPE[exec_type]
            order.status = status if status is not OrderStatus.NEW or not order.executions else order.status
        return self._event(order, m, f"EXEC_TYPE_{exec_type}")

    # ---- fills
    def _fill(self, order: OrderLifecycle, m) -> Execution | None:
        self._describe(order, m)
        quantity, price, side = _decimal(m.get(32)), _decimal(m.get(31)), SIDES.get(m.get(54) or "") or order.side
        symbol = m.get(55) or order.symbol
        if not (m.get(17) and symbol and side and quantity and price and quantity > 0 and price > 0):
            return self._incomplete(m, "A fill needs ExecID, Symbol, Side, LastQty, and LastPx")
        (trade_date, session), broker = self.clock.classify(m.event_time), _broker(m)
        key = (broker, m.get(17), trade_date)
        if key in self._fills or key in self._known:
            return self._warn(m, "CONFIRMED_DUPLICATE", f"ExecID {m.get(17)} was already counted")
        self._fills[key] = (order, len(order.executions))
        return Execution(
            symbol=canonical_symbol(symbol), source_symbol=symbol, side=side, quantity=quantity, price=price,
            executed_at=m.event_time, broker=broker, order_id=order.root_cl_ord_id, exec_id=m.get(17), exec_ref_id=m.get(19),
            order_time=order.order_time, limit_price=order.limit_price, trade_date=trade_date, market_session=session,
            fees=self._fees(order, m, quantity, price), strategy_id=order.strategy_id, execution_type=order.execution_type,
            planned_stop_price=order.planned_stop_price, planned_target_price=order.planned_target_price)

    @staticmethod
    def _fees(order: OrderLifecycle, m, quantity: Decimal, price: Decimal) -> Decimal | None:
        """The commission of this fill in dollars, or None when the total is not certain. A part is never taken for the whole."""
        commission = _decimal(m.get(12))
        if commission is None:
            return None
        times = {"1": quantity, "2": quantity * price, "3": Decimal(1)}.get(m.get(13) or "")
        problem = ("does not say how it is meant (tag 13)" if times is None else "is not in US dollars" if (m.get(479) or "USD").upper() != "USD"
                   else "is not the only fee (tag 136)" if (m.get(136) or "0") != "0" else None)
        if problem:
            order.warnings.append(f"The commission in message {m.sequence_no} {problem}, so the fees of this fill are unknown")
            return None
        return commission * times

    def _bust(self, order: OrderLifecycle, m, corrected: str | None) -> None:
        ref = m.get(19)
        found = next(((o, i) for (sender, exec_id, _), (o, i) in self._fills.items() if sender == _broker(m) and exec_id == ref), None)
        if found is None:
            return self._warn(m, "UNKNOWN_REFERENCE", f"No execution found for ExecRefID {ref}; totals are unchanged")
        owner, index = found
        replacement = None
        if corrected:
            replacement = self._fill(owner, m)
            if replacement is None:
                return None
        state = ExecutionState.SUPERSEDED if corrected else ExecutionState.CANCELLED
        owner.executions[index] = owner.executions[index].with_(state=state)
        if replacement is not None:                         # Keep the time of the original fill
            owner.executions.append(replacement.with_(
                executed_at=owner.executions[index].executed_at, trade_date=owner.executions[index].trade_date,
                market_session=owner.executions[index].market_session))
        self._settle(owner, OrderStatus.NEW)
        return self._event(owner, m, "FILL_CORRECTED" if corrected else "FILL_CANCELLED")

    def _after_fill(self, order: OrderLifecycle, m) -> None:
        self._settle(order, OrderStatus.NEW, leaves=_decimal(m.get(151)))
        for tag, name, ours in ((14, "CumQty", order.cum_qty), (6, "AvgPx", order.avg_price)):
            theirs = _decimal(m.get(tag))
            if theirs is not None and ours is not None and abs(theirs - ours) > AVG_TOLERANCE:
                order.warnings.append(f"{name} in message {m.sequence_no} is {theirs}, but {ours:.6f} was calculated and used")

    @staticmethod
    def _settle(order: OrderLifecycle, empty: OrderStatus, leaves: Decimal | None = None) -> None:
        filled = order.cum_qty
        if filled == 0:
            order.status = empty
        elif leaves == 0 or (order.order_qty is not None and filled >= order.order_qty):
            order.status = OrderStatus.FILLED
        else:
            order.status = OrderStatus.PARTIALLY_FILLED

    # ---- lookup and bookkeeping
    @staticmethod
    def _party(m) -> frozenset:
        """Both directions of one FIX session share an identity."""
        return frozenset((m.get(49), m.get(56)))

    def _key(self, m, cl_ord_id: str | None) -> tuple:
        return self._party(m), cl_ord_id

    def _find(self, m) -> OrderLifecycle | None:
        for cl_ord_id in (m.get(11), m.get(41)):
            if cl_ord_id and self._key(m, cl_ord_id) in self._by_cl_ord_id:
                return self._by_cl_ord_id[self._key(m, cl_ord_id)]
        return self._by_order_id.get((self._party(m), m.get(37))) if m.get(37) else None

    def _register(self, m, order: OrderLifecycle) -> OrderLifecycle:
        self.result.orders.append(order)
        for cl_ord_id in (m.get(11), m.get(41)):
            if cl_ord_id:
                self._by_cl_ord_id[self._key(m, cl_ord_id)] = order
        return order

    @staticmethod
    def _describe(order: OrderLifecycle, m) -> None:
        order.symbol = order.symbol or m.get(55)
        order.side = order.side or SIDES.get(m.get(54) or "")
        order.order_type = order.order_type or m.get(40)
        order.order_qty = order.order_qty or _decimal(m.get(38))
        order.limit_price = order.limit_price or _decimal(m.get(44))
        order.stop_price = order.stop_price or _decimal(m.get(99))
        order.kinds |= _kinds(m)
        if is_own(m.get(49), m.get(56)):
            order.strategy_id = order.strategy_id or m.get(STRATEGY)
            order.planned_stop_price = order.planned_stop_price or _decimal(m.get(PLANNED_STOP))
            order.planned_target_price = order.planned_target_price or _decimal(m.get(PLANNED_TARGET))

    def _is_equity(self, m) -> bool:
        kind, currency = m.get(167), m.get(15)
        if kind and kind.upper() not in EQUITY_TYPES:
            self._incomplete(m, f"SecurityType {kind} is not an equity")
            return False
        if currency and currency.upper() != "USD":
            self._incomplete(m, f"Currency {currency} is not supported")
            return False
        return True

    @staticmethod
    def _event(order: OrderLifecycle, m, name: str) -> None:
        order.events.append(OrderEvent(m.sequence_no, name, order.status, m.event_time))

    def _warn(self, m, code: str, text: str) -> None:
        self.result.warnings.append((m.sequence_no, code, text))

    @staticmethod
    def _incomplete(m, reason: str) -> None:
        m.status, m.reason = FixStatus.INCOMPLETE, reason
