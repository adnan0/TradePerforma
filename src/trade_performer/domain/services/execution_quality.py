"""Slippage and what is normal for it, price improvement, timing, and efficiency score (SRS Section 8.4, formula set 1.2).

Slippage of an order = cost of trading (half of the spread) + movement of the price between the reference price and the fill. The cost model says what the first
part usually is, and how far the price usually moves in this stock at this time of day. Together they give the normal range, which holds 9 of 10 ordinary fills.
"""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from functools import cached_property
from uuid import UUID

import numpy as np

from ..config import AnalysisConfig
from ..enums import ExecutionType
from ..models import ZERO, Bar, Execution, Fill, Trade
from .order_cost import CostEstimate, OrderCostModel, OrderToPrice, StockFigures
from .sessions import MINUTE, SessionClock

BPS = Decimal(10_000)
HUNDRED = Decimal(100)
SMALLEST = Decimal("0.000001")                          # Stored values have six decimals

# The normal range. The training uses the same numbers, so they are not settings.
AT_ONCE = timedelta(minutes=5)                          # An order whose first fill came later waited for its price
AROUND = timedelta(minutes=30)                          # Before and after the order: how much the price moved in this hour
LONGEST_GAP, FEWEST_MOVES = 5, 10                       # Minutes between two prices that are compared, and how many such pairs are needed
MOST_SPREADS = 2                                        # A real fill is hardly ever further outside the market than this, see AroundFill.is_off_market
HALF_MINUTE = timedelta(seconds=30)                     # Usual age of the last full minute. Used when the reference price itself is not known

WITHIN, ABOVE, BELOW = "WITHIN_NORMAL", "ABOVE_NORMAL", "BELOW_NORMAL"
FIXED_SCALE = "FIXED_SCALE"
NOT_IMMEDIATE = "so the cost of an immediate order does not apply"
NO_MINUTES = "No one-minute market data"
NO_MODEL = "The order cost model is not installed"
NO_PRICES = "There are no daily prices from before this day, and too few one-minute prices with a trading volume, so the usual cost of this stock cannot be calculated"
NO_VOLUME = "The daily prices have no trading volume, so the usual cost of this stock cannot be calculated"


class BarSeries:
    """One-minute bars for one symbol, searchable by time."""

    def __init__(self, bars: Sequence[Bar]):
        self.bars = sorted(bars, key=lambda b: b.start)
        self._starts = [b.start for b in self.bars]

    def last_completed_before(self, at: datetime) -> Bar | None:
        """The latest bar that had ended by `at`; never one that ends later."""
        i = bisect_right(self._starts, at - MINUTE) - 1
        return self.bars[i] if i >= 0 else None

    def between(self, start: datetime, end: datetime) -> list[Bar]:
        return self.bars[bisect_left(self._starts, start):bisect_left(self._starts, end)]

    @cached_property
    def _minutes(self) -> np.ndarray:
        return np.array([s.timestamp() for s in self._starts]) // 60

    @cached_property
    def _logs(self) -> np.ndarray:
        return np.log([float(b.close) for b in self.bars])

    def movement(self, start: datetime, end: datetime, opened: datetime, factors: np.ndarray) -> float | None:
        """Average price change from one minute to the next between two times of one regular session, in bps. Each change is divided by the factor of its
        minute after the open, so the result is the movement in an average minute of the day. None with too few prices."""
        part = slice(bisect_left(self._starts, start), bisect_left(self._starts, end))
        minutes = self._minutes[part]
        gaps = np.diff(minutes)
        near = (gaps > 0) & (gaps <= LONGEST_GAP)
        if np.count_nonzero(near) < FEWEST_MOVES:
            return None
        changes = np.abs(np.diff(self._logs[part])) * 10_000
        at = (minutes[1:] - opened.timestamp() // 60).astype(int)
        return float((changes[near] / np.sqrt(gaps[near]) / factors[at[near]]).mean())


@dataclass(frozen=True, slots=True)
class Measure:
    value: Decimal | None
    reason: str = ""
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Normal:
    """What is normal for an order, or for several together, in bps: the expected cost, and the two reasons why a fill differs from it."""
    cost: float
    half_spread: float                                  # The usual one at that time of day
    random: float                                       # The price moves until the fill. This evens out over many orders
    error: float                                        # The expected cost can be wrong. This evens out only over different stocks, see `over_stocks`
    warnings: frozenset[str] = frozenset()

    @property
    def half_width(self) -> Decimal:
        """The normal range is the expected cost, plus and minus this."""
        return rounded(math.hypot(self.random, self.error))


@dataclass(frozen=True, slots=True)
class AroundFill:
    """The lowest and the highest market price around a fill, in the same session."""
    execution: Execution
    low: Decimal | None = None
    high: Decimal | None = None
    reason: str = ""                                    # Why these prices are not known
    spread_bps: float = 0.0                             # The usual quoted spread of the stock at this time of day. 0 when it is not known

    @property
    def nearest(self) -> Decimal:
        """The price of this range that is closest to the fill: the fill price itself, unless it is outside."""
        return min(max(self.execution.price, self.low), self.high)

    @property
    def outside_bps(self) -> Decimal:
        """How far the fill price is outside this range. 0 when it is inside."""
        return abs(self.execution.price - self.nearest) / self.nearest * BPS

    def is_off_market(self, tolerance_bps: Decimal) -> bool:
        """Is the price too far away to be a real one? Trades below a round lot, 100 shares for most stocks, do not count in the highest and lowest price of the
        market, so a small order can be filled a little outside, most of all in the first minute of the day. Checked with 1,414 real fills of one investor from 2020
        to 2024: 58 are more than 10 bps outside, and 2 of them also more than two spreads."""
        return self.low is not None and self.outside_bps > max(tolerance_bps, rounded(MOST_SPREADS * self.spread_bps))


@dataclass(frozen=True, slots=True)
class TradeQuality:
    slippage_bps: Measure
    expected_cost_bps: Measure
    slippage_range_bps: Measure
    excess_slippage_bps: Measure
    excess_cost_usd: Measure
    price_improvement_bps: Measure
    entry_timing: Measure
    exit_timing: Measure
    slippage_score: Measure
    efficiency_score: Measure
    normal: Normal | None                               # For the normal range of several trades together. Not stored
    fills: tuple[AroundFill, ...]                       # Each fill beside the market, for the findings. Not stored


@dataclass(frozen=True, slots=True)
class _Order:
    fills: tuple[Fill, ...]                             # Earliest first
    quantity: Decimal
    value: Decimal

    @property
    def sample(self) -> Execution:
        return self.fills[0].execution

    @property
    def average(self) -> Decimal:
        return self.value / self.quantity

    @property
    def sent(self) -> datetime:
        """Without an order time, the first fill is the best that is known."""
        return self.sample.order_time or self.sample.executed_at


def rounded(value: float) -> Decimal:
    """The one place where figures of the cost model, which are binary fractions, become decimal numbers."""
    return Decimal(repr(round(value, 6)))


def _orders(fills: Sequence[Fill]) -> list[_Order]:
    grouped: dict[object, list[Fill]] = defaultdict(list)
    for f in fills:
        grouped[f.execution.order_id or f.execution.execution_id].append(f)
    return [_Order(tuple(sorted(g, key=lambda f: f.execution.executed_at)), sum((f.quantity for f in g), ZERO), sum((f.value for f in g), ZERO))
            for g in grouped.values()]


def _weighted(parts: list[tuple[Decimal, Decimal]]) -> Decimal:
    return sum((v * w for v, w in parts), ZERO) / sum((w for _, w in parts), ZERO)


def _reference(order: _Order, bars: BarSeries | None, clock: SessionClock, max_age: int) -> Bar | str:
    """The last full minute before the order, or why there is none."""
    at = order.sample.order_time
    if at is None:
        return "The source has no order time"
    if bars is None:
        return NO_MINUTES
    bar = bars.last_completed_before(at)
    if bar is None or at - (bar.start + MINUTE) > timedelta(minutes=max_age) or not clock.same_session(bar.start, at):
        return f"No market bar in the {max_age} minutes before the order"
    return bar


def arrival_slippage(order: _Order, reference: Bar | str) -> Measure:
    if isinstance(reference, str):
        return Measure(None, reference)
    return Measure(order.sample.side.sign * (order.average - reference.close) / reference.close * BPS)


# ---- what is normal for an order
def _to_price(order: _Order, reference: Bar | str, stock: StockFigures | str, model: OrderCostModel, clock: SessionClock) -> OrderToPrice | str:
    """The order as the cost model sees it, or why it has no expected cost. The broker reports cover orders that were filled at once, in regular hours.
    `stock` can be the reason why nothing could be calculated for the stock."""
    e, first, last = order.sample, order.fills[0].execution.executed_at, order.fills[-1].execution.executed_at
    position = clock.position(first)
    if e.waits:
        return f"The order type waits for a price or a time, {NOT_IMMEDIATE}"
    if position is None or clock.position(last) is None:
        return "The order was filled outside regular trading hours, and the expected cost covers only regular hours"
    if clock.position(order.sent) is None:
        return f"The order waited for the market to open, {NOT_IMMEDIATE}"
    if len({at.astimezone(clock.tz).date() for at in (order.sent, first, last)}) > 1:
        return f"The order was worked on more than one day, {NOT_IMMEDIATE}"
    algorithmic = e.execution_type is ExecutionType.ALGO             # Compared with one market order of the full size, whatever the algorithm did
    if not algorithmic and e.limit_price is None and first - order.sent > AT_ONCE:
        return f"The order waited more than 5 minutes for its first fill, {NOT_IMMEDIATE}"
    if isinstance(stock, str):
        return stock
    if not algorithmic and e.limit_price is not None:
        if isinstance(reference, str):
            return reference
        room = e.side.sign * (e.limit_price - reference.close) / reference.close * BPS
        if float(room) < model.half_spread(stock, position):
            return f"The limit order waited for its price, {NOT_IMMEDIATE}"
    return OrderToPrice(stock, float(order.value), float(order.quantity), algorithmic or e.limit_price is None, e.broker, position)


def _normal(order: _Order, reference: Bar | str, asked: OrderToPrice, cost: CostEstimate, bars: BarSeries | None, model: OrderCostModel, clock: SessionClock) -> Normal:
    """The normal range of one order. The price starts to move at the reference price, the close of the last full minute."""
    sent, day = order.sent, order.fills[0].execution.executed_at.astimezone(clock.tz).date()
    opened, closed = clock.hours(day)
    length = (closed - opened) // MINUTE
    local = bars.movement(max(sent - AROUND, opened), min(sent + AROUND, closed), opened, model.move_factors(asked.stock, length)) if bars else None
    start = sent - HALF_MINUTE if isinstance(reference, str) else reference.start + MINUTE
    fills = [(float(f.value / order.value), (f.execution.executed_at - opened) / MINUTE) for f in order.fills]
    random = model.random_bps(asked.stock, length, max((start - opened) / MINUTE, 0.0), fills, local)
    notes = (("NEW_STOCK", cost.new_stock), ("LARGE_ORDER", cost.unusual_size), ("OTHER_PERIOD", model.is_other_period(day)),
             ("ALGO_ORDER", order.sample.execution_type is ExecutionType.ALGO))
    return Normal(cost.bps, model.half_spread(asked.stock, asked.position), random, cost.error_bps, frozenset(code for code, applies in notes if applies))


def in_one_stock(parts: Sequence[tuple[Normal, float]]) -> Normal:
    """Several orders in one stock, each with its value in USD."""
    total = math.fsum(value for _, value in parts)
    cost, half_spread, error = (math.fsum(getattr(n, name) * value for n, value in parts) / total for name in ("cost", "half_spread", "error"))
    return Normal(cost, half_spread, math.hypot(*(n.random * value for n, value in parts)) / total, error, frozenset().union(*(n.warnings for n, _ in parts)))


def over_stocks(trades: Sequence[tuple[str, Normal, float]], model: OrderCostModel) -> Normal:
    """Several trades, each with its symbol and its value in USD. An expected cost is mostly wrong because the spread of the stock differs from the calculated one.
    That is the same for all trades in this stock, but it evens out over different stocks. What all stocks have in common stays, however many there are."""
    by_stock: dict[str, list[tuple[Normal, float]]] = defaultdict(list)
    for symbol, normal, value in trades:
        by_stock[symbol].append((normal, value))
    stocks = [(in_one_stock(parts), math.fsum(value for _, value in parts)) for parts in by_stock.values()]
    out, total = in_one_stock(stocks), math.fsum(value for _, value in stocks)              # Right for everything but the error
    own, common = math.hypot(*(n.error * value for n, value in stocks)) / total, model.common_error(out.half_spread, out.cost)
    return replace(out, error=math.hypot(own, common) if len(stocks) > 1 else max(own, common))


def verdict(excess: Decimal, half_width: Decimal) -> str:
    return WITHIN if abs(excess) <= half_width else ABOVE if excess > 0 else BELOW


def _against_normal(slippage: Measure, normals: Sequence[Normal | str], orders: Sequence[_Order]) -> tuple[Measure, Measure, Measure, Measure, Normal | None]:
    """Expected cost, half width of the normal range, and by how much slippage differs from the expected cost, in bps and in USD. Like slippage itself, they
    exist only when every order of the trade has them."""
    reason = next((n for n in normals if isinstance(n, str)), None)
    if reason:
        none = Measure(None, reason)
        difference = Measure(None, slippage.reason or reason)
        return none, none, difference, difference, None
    normal = in_one_stock([(n, float(o.value)) for n, o in zip(normals, orders)])
    cost, notes = rounded(normal.cost), tuple(sorted(normal.warnings))
    known = Measure(cost, warnings=notes), Measure(normal.half_width, warnings=notes)
    if slippage.value is None:
        return *known, Measure(None, slippage.reason), Measure(None, slippage.reason), None
    excess = slippage.value - cost
    value = sum((o.value for o in orders), ZERO)
    return (*known, Measure(excess, warnings=(*notes, verdict(excess, normal.half_width))), Measure(excess * value / BPS, warnings=notes), normal)


def _slippage_score(slippage: Measure, excess: Measure, width: Measure, cap: Decimal) -> Measure:
    """100 at or below the expected cost, 50 at the edge of the normal range, 0 at twice that distance. Without a normal range, from 100 at zero to 0 at the cap."""
    if slippage.value is None:
        return Measure(None, slippage.reason)
    over, zero_at, warnings = (slippage.value, cap, (FIXED_SCALE,)) if excess.value is None else (excess.value, 2 * max(width.value, SMALLEST), ())
    return Measure(HUNDRED * (1 - min(max(over, ZERO), zero_at) / zero_at), warnings=warnings)


# ---- other measures
def price_improvement(order: _Order) -> Measure:
    limit = order.sample.limit_price
    if limit is None:
        return Measure(None, "The order has no limit price")
    return Measure(order.sample.side.sign * (limit - order.average) / limit * BPS)


def market_around(e: Execution, bars: BarSeries | None, clock: SessionClock, config: AnalysisConfig, spread_bps: float = 0.0) -> AroundFill:
    if bars is None:
        return AroundFill(e, reason=NO_MINUTES)
    cfg, half = config.timing, timedelta(minutes=config.timing.window_minutes)
    opened, closed = clock.session_limits(e.executed_at)
    window = bars.between(max(e.executed_at - half, opened), min(e.executed_at + half, closed))
    if len(window) < cfg.min_bars:
        return AroundFill(e, reason=f"Fewer than {cfg.min_bars} market bars around the fill")
    return AroundFill(e, min(b.low for b in window), max(b.high for b in window), spread_bps=spread_bps)


def timing_score(x: AroundFill, config: AnalysisConfig) -> Measure:
    if x.low is None:
        return Measure(None, x.reason)
    if x.high == x.low:
        return Measure(None, "The market price did not move in the window")
    if x.outside_bps > config.timing.range_tolerance_bps:
        return Measure(None, "The fill price is outside the range seen by this data feed")
    gap = x.high - x.nearest if x.execution.side.sign > 0 else x.nearest - x.low
    return Measure(gap / (x.high - x.low) * HUNDRED, warnings=("PRICE_OUTSIDE_FEED_RANGE",) if x.outside_bps else ())


def _combine(measures: list[tuple[Measure, Decimal]]) -> Measure:
    """Weighted average; unavailable when any part is, so a partial figure is never shown as the whole."""
    for m, _ in measures:
        if m.value is None:
            return m
    return Measure(_weighted([(m.value, w) for m, w in measures]),
                   warnings=tuple(sorted({w for m, _ in measures for w in m.warnings})))


def assess_trades(trades: Sequence[Trade], bars: Mapping[str, BarSeries], clock: SessionClock, config: AnalysisConfig, model: OrderCostModel | None = None,
                  stocks: Mapping[UUID, StockFigures | str] | None = None) -> dict[UUID, TradeQuality]:
    """The measures of each trade, by trade_id. `stocks` has the figures of its stock for the cost model, or the reason why there are none. The model prices the
    orders of all trades in one go."""
    def spread(e: Execution, stock: StockFigures | str) -> float:
        """The usual one at the time of the fill. Outside regular hours: that of the first minute, which is the widest of the day."""
        return 2 * model.half_spread(stock, clock.position(e.executed_at) or 0) if model and not isinstance(stock, str) else 0.0
    prepared, figures = [], {x.trade_id: (stocks or {}).get(x.trade_id, NO_PRICES) for x in trades}
    for x in trades:
        orders = _orders(x.entries) + _orders(x.exits)
        references = [_reference(o, bars.get(x.symbol), clock, config.slippage.max_reference_age_minutes) for o in orders]
        asked = [_to_price(o, r, figures[x.trade_id], model, clock) if model else NO_MODEL for o, r in zip(orders, references)]
        prepared.append((x, orders, references, asked))
    costs = iter(model.expected_costs([a for *_, asked in prepared for a in asked if not isinstance(a, str)]) if model else ())
    out = {}
    for x, orders, references, asked in prepared:
        series = bars.get(x.symbol)
        normals = [a if isinstance(a, str) else _normal(o, r, a, next(costs), series, model, clock) for o, r, a in zip(orders, references, asked)]
        fills = [market_around(f.execution, series, clock, config, spread(f.execution, figures[x.trade_id])) for f in x.entries + x.exits]
        out[x.trade_id] = _assess(x, orders, references, normals, fills, config)
    return out


def assess_trade(trade: Trade, bars: BarSeries | None, clock: SessionClock, config: AnalysisConfig, model: OrderCostModel | None = None,
                 stock: StockFigures | str = NO_PRICES) -> TradeQuality:
    return assess_trades([trade], {trade.symbol: bars} if bars else {}, clock, config, model, {trade.trade_id: stock})[trade.trade_id]


def _assess(trade: Trade, orders: list[_Order], references: list[Bar | str], normals: list[Normal | str], fills: list[AroundFill], config: AnalysisConfig) -> TradeQuality:
    slippage = _combine([(arrival_slippage(o, r), o.value) for o, r in zip(orders, references)])
    expected, width, excess, excess_usd, normal = _against_normal(slippage, normals, orders)
    improvement = _combine([(price_improvement(o), o.value) for o in orders])
    timing = [(timing_score(x, config), f.quantity) for x, f in zip(fills, trade.entries + trade.exits)]
    entry, exits = _combine(timing[:len(trade.entries)]), timing[len(trade.entries):]
    exit_ = _combine(exits) if exits else Measure(None, "The trade is still open")
    score = _slippage_score(slippage, excess, width, config.slippage.score_cap_bps)
    parts = [m.value for m in (entry, exit_, score) if m.value is not None]
    efficiency = (Measure(sum(parts, ZERO) / len(parts)) if len(parts) >= 2
                  else Measure(None, "Fewer than two of the three components are available"))
    return TradeQuality(slippage, expected, width, excess, excess_usd, improvement, entry, exit_, score, efficiency, normal, tuple(fills))


def planned_risk_reward(trade: Trade) -> Measure:
    e = trade.first
    stop, target = e.planned_stop_price, e.planned_target_price
    if stop is None or target is None:
        return Measure(None, "No planned stop and target are recorded")
    risk = trade.direction.sign * (trade.avg_entry - stop)
    if risk <= 0:
        return Measure(None, "The planned stop is on the wrong side of the entry price")
    return Measure(trade.direction.sign * (target - trade.avg_entry) / risk)
