"""Slippage, price improvement, timing, and efficiency score (SRS Section 8.4)."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from ..config import AnalysisConfig
from ..models import ZERO, Bar, Execution, Fill, Trade
from .sessions import SessionClock

MINUTE = timedelta(minutes=1)
BPS = Decimal(10_000)
HUNDRED = Decimal(100)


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


@dataclass(frozen=True, slots=True)
class Measure:
    value: Decimal | None
    reason: str = ""
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TradeQuality:
    slippage_bps: Measure
    price_improvement_bps: Measure
    entry_timing: Measure
    exit_timing: Measure
    slippage_score: Measure
    efficiency_score: Measure


@dataclass(frozen=True, slots=True)
class _Order:
    sample: Execution
    quantity: Decimal
    value: Decimal

    @property
    def average(self) -> Decimal:
        return self.value / self.quantity


def _orders(fills: Sequence[Fill]) -> list[_Order]:
    grouped: dict[object, list[Fill]] = defaultdict(list)
    for f in fills:
        grouped[f.execution.order_id or f.execution.execution_id].append(f)
    return [_Order(g[0].execution, sum((f.quantity for f in g), ZERO), sum((f.value for f in g), ZERO))
            for g in grouped.values()]


def _weighted(parts: list[tuple[Decimal, Decimal]]) -> Decimal:
    return sum((v * w for v, w in parts), ZERO) / sum((w for _, w in parts), ZERO)


def arrival_slippage(order: _Order, bars: BarSeries | None, clock: SessionClock, max_age: int) -> Measure:
    at = order.sample.order_time
    if at is None:
        return Measure(None, "The source has no order time")
    if bars is None:
        return Measure(None, "No one-minute market data")
    bar = bars.last_completed_before(at)
    if bar is None or at - (bar.start + MINUTE) > timedelta(minutes=max_age) or not clock.same_session(bar.start, at):
        return Measure(None, f"No market bar in the {max_age} minutes before the order")
    return Measure(order.sample.side.sign * (order.average - bar.close) / bar.close * BPS)


def price_improvement(order: _Order) -> Measure:
    limit = order.sample.limit_price
    if limit is None:
        return Measure(None, "The order has no limit price")
    return Measure(order.sample.side.sign * (limit - order.average) / limit * BPS)


def timing_score(fill: Fill, bars: BarSeries | None, clock: SessionClock, config: AnalysisConfig) -> Measure:
    if bars is None:
        return Measure(None, "No one-minute market data")
    e, cfg = fill.execution, config.timing
    half = timedelta(minutes=cfg.window_minutes)
    opened, closed = clock.session_limits(e.executed_at)
    window = bars.between(max(e.executed_at - half, opened), min(e.executed_at + half, closed))
    if len(window) < cfg.min_bars:
        return Measure(None, f"Fewer than {cfg.min_bars} market bars around the fill")
    high, low = max(b.high for b in window), min(b.low for b in window)
    if high == low:
        return Measure(None, "The market price did not move in the window")
    price, warnings = e.price, ()
    if not low <= price <= high:
        edge = high if price > high else low
        if abs(price - edge) / edge * BPS > cfg.range_tolerance_bps:
            return Measure(None, "The fill price is outside the range seen by this data feed")
        price, warnings = edge, ("PRICE_OUTSIDE_FEED_RANGE",)
    gap = high - price if e.side.sign > 0 else price - low
    return Measure(gap / (high - low) * HUNDRED, warnings=warnings)


def _combine(measures: list[tuple[Measure, Decimal]]) -> Measure:
    """Weighted average; unavailable when any part is, so a partial figure is never shown as the whole."""
    for m, _ in measures:
        if m.value is None:
            return m
    return Measure(_weighted([(m.value, w) for m, w in measures]),
                   warnings=tuple(sorted({w for m, _ in measures for w in m.warnings})))


def assess_trade(trade: Trade, bars: BarSeries | None, clock: SessionClock, config: AnalysisConfig) -> TradeQuality:
    orders = _orders(trade.entries) + _orders(trade.exits)
    slippage = _combine([(arrival_slippage(o, bars, clock, config.slippage.max_reference_age_minutes), o.value) for o in orders])
    improvement = _combine([(price_improvement(o), o.value) for o in orders])
    entry = _combine([(timing_score(f, bars, clock, config), f.quantity) for f in trade.entries])
    exit_ = (_combine([(timing_score(f, bars, clock, config), f.quantity) for f in trade.exits])
             if trade.exits else Measure(None, "The trade is still open"))
    cap = config.slippage.score_cap_bps
    score = (Measure(None, slippage.reason) if slippage.value is None
             else Measure(HUNDRED * (1 - min(max(slippage.value, ZERO), cap) / cap)))
    parts = [m.value for m in (entry, exit_, score) if m.value is not None]
    efficiency = (Measure(sum(parts, ZERO) / len(parts)) if len(parts) >= 2
                  else Measure(None, "Fewer than two of the three components are available"))
    return TradeQuality(slippage, improvement, entry, exit_, score, efficiency)


def planned_risk_reward(trade: Trade) -> Measure:
    e = trade.first
    stop, target = e.planned_stop_price, e.planned_target_price
    if stop is None or target is None:
        return Measure(None, "No planned stop and target in the source")
    risk = trade.direction.sign * (trade.avg_entry - stop)
    if risk <= 0:
        return Measure(None, "The planned stop is on the wrong side of the entry price")
    return Measure(trade.direction.sign * (target - trade.avg_entry) / risk)
