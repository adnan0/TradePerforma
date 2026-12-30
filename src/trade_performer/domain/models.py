"""Immutable domain records. No I/O and no framework imports."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from .enums import (
    Direction,
    ExecutionState,
    ExecutionType,
    FindingType,
    MarketSession,
    MetricStatus,
    PnlBasis,
    Regime,
    Severity,
    Side,
    TradeStatus,
    VolatilityState,
)

FORMULA_VERSION = "1.2"
ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class Execution:
    """One fill, from any source."""
    symbol: str
    side: Side
    quantity: Decimal
    price: Decimal
    executed_at: datetime                       # UTC
    source_symbol: str = ""
    fees: Decimal | None = None                 # None means unknown, never zero (BR-003)
    broker: str | None = None
    strategy_id: str | None = None
    trader: str | None = None
    execution_type: ExecutionType = ExecutionType.UNKNOWN
    exec_id: str | None = None
    exec_ref_id: str | None = None
    order_id: str | None = None
    order_time: datetime | None = None          # UTC
    limit_price: Decimal | None = None
    planned_stop_price: Decimal | None = None
    planned_target_price: Decimal | None = None
    pair_id: UUID | None = None                 # Links the two halves of a round-trip row
    sell_may_open_short: bool = False           # Set when the user says the source uses SELL for short sales
    waits: bool = False                         # The order type waits for a price or a time, for example a stop order. Only FIX messages and tickets tell
    trade_date: date | None = None
    market_session: MarketSession | None = None
    state: ExecutionState = ExecutionState.ACTIVE
    execution_id: UUID = field(default_factory=uuid4)

    @property
    def value(self) -> Decimal:
        return self.quantity * self.price

    def with_(self, **changes) -> Execution:
        return replace(self, **changes)


@dataclass(frozen=True, slots=True)
class Fill:
    """The part of an execution used by one trade. A reversal splits an execution between two trades."""
    execution: Execution
    quantity: Decimal

    @property
    def value(self) -> Decimal:
        return self.quantity * self.execution.price

    @property
    def fees(self) -> Decimal | None:
        e = self.execution
        return None if e.fees is None else e.fees * self.quantity / e.quantity


@dataclass(frozen=True, slots=True)
class Trade:
    """All fills from the moment a position opens until it returns to zero (SRS 8.3)."""
    symbol: str
    direction: Direction
    entries: tuple[Fill, ...]
    exits: tuple[Fill, ...]
    status: TradeStatus
    trade_id: UUID = field(default_factory=uuid4)

    @property
    def first(self) -> Execution:
        return self.entries[0].execution

    @property
    def broker(self) -> str | None:
        return self.first.broker

    @property
    def strategy_id(self) -> str | None:
        return self.first.strategy_id

    @property
    def execution_type(self) -> ExecutionType:
        kinds = {f.execution.execution_type for f in self.entries + self.exits}
        return kinds.pop() if len(kinds) == 1 else ExecutionType.UNKNOWN if ExecutionType.UNKNOWN in kinds else ExecutionType.MIXED

    @property
    def quantity(self) -> Decimal:
        return sum((f.quantity for f in self.entries), ZERO)

    @property
    def exit_quantity(self) -> Decimal:
        return sum((f.quantity for f in self.exits), ZERO)

    @property
    def entry_at(self) -> datetime:
        return self.first.executed_at

    @property
    def exit_at(self) -> datetime | None:
        return self.exits[-1].execution.executed_at if self.status is TradeStatus.CLOSED else None

    @property
    def entry_trade_date(self) -> date | None:
        return self.first.trade_date

    @property
    def exit_trade_date(self) -> date | None:
        return self.exits[-1].execution.trade_date if self.status is TradeStatus.CLOSED else None

    @property
    def entry_bucket(self) -> MarketSession | None:
        return self.first.market_session

    @property
    def avg_entry(self) -> Decimal:
        return sum((f.value for f in self.entries), ZERO) / self.quantity

    @property
    def avg_exit(self) -> Decimal | None:
        return sum((f.value for f in self.exits), ZERO) / self.exit_quantity if self.exits else None

    @property
    def gross_pnl(self) -> Decimal | None:
        if self.status is not TradeStatus.CLOSED:
            return None
        return self.direction.sign * (sum((f.value for f in self.exits), ZERO) - sum((f.value for f in self.entries), ZERO))

    @property
    def fees(self) -> Decimal | None:
        parts = [f.fees for f in self.entries + self.exits]
        return None if any(p is None for p in parts) else sum(parts, ZERO)

    @property
    def net_pnl(self) -> Decimal | None:
        g, f = self.gross_pnl, self.fees
        return None if g is None or f is None else g - f

    def pnl(self, basis: PnlBasis) -> Decimal | None:
        return self.net_pnl if basis is PnlBasis.NET else self.gross_pnl

    @property
    def holding_minutes(self) -> float | None:
        return None if self.exit_at is None else (self.exit_at - self.entry_at).total_seconds() / 60


@dataclass(frozen=True, slots=True)
class Bar:
    start: datetime                             # UTC, inclusive start of the interval
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None = None               # None means the source has no volume


@dataclass(frozen=True, slots=True)
class DailyBar:
    day: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None = None               # None means the source has no volume


@dataclass(frozen=True, slots=True)
class RegimeResult:
    symbol: str
    trade_date: date
    label: Regime
    reason: str = ""
    sma_fast: float | None = None
    sma_slow: float | None = None
    rsi: float | None = None
    close: float | None = None
    volatility_score: float | None = None
    volatility_state: VolatilityState = VolatilityState.UNAVAILABLE
    method_version: str = FORMULA_VERSION


@dataclass(frozen=True, slots=True)
class MetricResult:
    metric_name: str
    value: Decimal | None
    unit: str
    sample_size: int
    status: MetricStatus = MetricStatus.OK
    basis: PnlBasis | None = None
    benchmark: str | None = None
    group_by: str | None = None
    group_value: str | None = None
    trade_id: UUID | None = None
    warnings: tuple[str, ...] = ()
    formula_version: str = FORMULA_VERSION


@dataclass(frozen=True, slots=True)
class Finding:
    finding_type: FindingType
    severity: Severity
    message: str
    evidence: dict
    rule_parameters: dict
    trade_ids: tuple[UUID, ...] = ()
    strategy_id: str | None = None


@dataclass(frozen=True, slots=True)
class FieldError:
    code: str
    field: str
    original: str
    reason: str
