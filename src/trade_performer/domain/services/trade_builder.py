"""Build round-trip trades from executions (SRS Section 8.3)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from ..enums import Direction, ExecutionState, Side, TradeStatus
from ..models import ZERO, Execution, Fill, Trade


@dataclass(slots=True)
class BuildResult:
    trades: list[Trade] = field(default_factory=list)
    unmatched_sells: list[Fill] = field(default_factory=list)

    @property
    def closed(self) -> list[Trade]:
        return [t for t in self.trades if t.status is TradeStatus.CLOSED]

    @property
    def open(self) -> list[Trade]:
        return [t for t in self.trades if t.status is TradeStatus.OPEN]


@dataclass(slots=True)
class _Position:
    direction: Direction
    entries: list[Fill] = field(default_factory=list)
    exits: list[Fill] = field(default_factory=list)
    size: Decimal = ZERO


def build_trades(executions: Iterable[Execution]) -> BuildResult:
    result = BuildResult()
    pairs: dict[object, list[Execution]] = defaultdict(list)
    groups: dict[tuple, list[Execution]] = defaultdict(list)
    for e in executions:
        if e.state is not ExecutionState.ACTIVE:
            continue
        if e.pair_id is not None:
            pairs[e.pair_id].append(e)
        else:
            groups[(e.symbol, e.broker, e.strategy_id)].append(e)

    for legs in pairs.values():
        entry, exit_ = legs                                 # The import stores entry first, exit second
        direction = Direction.LONG if entry.side is Side.BUY else Direction.SHORT
        result.trades.append(Trade(entry.symbol, direction, (Fill(entry, entry.quantity),), (Fill(exit_, exit_.quantity),),
                                   TradeStatus.CLOSED))
    for group in groups.values():
        _build_group(sorted(group, key=lambda e: e.executed_at), result)

    result.trades.sort(key=lambda t: (t.exit_at or t.entry_at, t.entry_at))
    return result


def _build_group(executions: list[Execution], result: BuildResult) -> None:
    position: _Position | None = None
    for e in executions:
        remaining = e.quantity
        while remaining > 0:
            if position is None:
                if e.side is Side.SELL and not e.sell_may_open_short:
                    result.unmatched_sells.append(Fill(e, remaining))
                    break
                position = _Position(Direction.LONG if e.side is Side.BUY else Direction.SHORT)
            adds = (e.side is Side.BUY) == (position.direction is Direction.LONG)
            if adds:
                if e.side is Side.SELL and not e.sell_may_open_short:   # A plain SELL cannot enlarge a short
                    result.unmatched_sells.append(Fill(e, remaining))
                    break
                position.entries.append(Fill(e, remaining))
                position.size += remaining
                break
            quantity = min(remaining, position.size)
            position.exits.append(Fill(e, quantity))
            position.size -= quantity
            remaining -= quantity
            if position.size == 0:
                result.trades.append(_to_trade(e.symbol, position, TradeStatus.CLOSED))
                position = None
    if position is not None:
        result.trades.append(_to_trade(executions[0].symbol, position, TradeStatus.OPEN))


def _to_trade(symbol: str, p: _Position, status: TradeStatus) -> Trade:
    return Trade(symbol, p.direction, tuple(p.entries), tuple(p.exits), status)


@dataclass(frozen=True, slots=True)
class OpenPosition:
    trade: Trade
    open_quantity: Decimal
    open_cost: Decimal                  # Value of the entry fills still open, first-in first-out
    realized_gross: Decimal

    def unrealized(self, mark: Decimal) -> Decimal:
        return self.trade.direction.sign * (mark * self.open_quantity - self.open_cost)


def open_position(trade: Trade) -> OpenPosition:
    """Split an open trade into its realized part and what is still held, first-in first-out."""
    to_close, matched_cost = trade.exit_quantity, ZERO
    for f in trade.entries:
        used = min(to_close, f.quantity)
        matched_cost += used * f.execution.price
        to_close -= used
    total_cost = sum((f.value for f in trade.entries), ZERO)
    exit_value = sum((f.value for f in trade.exits), ZERO)
    return OpenPosition(trade, trade.quantity - trade.exit_quantity, total_cost - matched_cost,
                        trade.direction.sign * (exit_value - matched_cost))
