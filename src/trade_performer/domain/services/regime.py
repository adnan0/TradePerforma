"""Deterministic market-regime classification (SRS Section 8.5).

Indicators use floating point because they are not money.
"""
from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Iterable, Sequence
from datetime import date
from functools import cache
from statistics import median

from ..config import RegimeConfig, VolatilityConfig
from ..enums import Direction, Regime, VolatilityState
from ..models import DailyBar, RegimeResult

TRADING_DAYS = 252


def wilder_rsi(closes: Sequence[float], period: int) -> float:
    changes = [b - a for a, b in zip(closes, closes[1:])]
    gain = sum(max(c, 0) for c in changes[:period]) / period
    loss = sum(max(-c, 0) for c in changes[:period]) / period
    for c in changes[period:]:
        gain = (gain * (period - 1) + max(c, 0)) / period
        loss = (loss * (period - 1) + max(-c, 0)) / period
    if loss == 0:
        return 50.0 if gain == 0 else 100.0
    return 100 - 100 / (1 + gain / loss)


def sample_stdev(values: Sequence[float]) -> float:
    """Same measure as `statistics.stdev`, without its exact fractions, which are far slower and not needed here."""
    mean = math.fsum(values) / len(values)
    return math.sqrt(math.fsum((v - mean) ** 2 for v in values) / (len(values) - 1))


def classify_regime(
    symbol: str, trade_date: date, bars: Sequence[DailyBar], regime: RegimeConfig, volatility: VolatilityConfig,
    split_adjusted: bool = False,
) -> RegimeResult:
    return classify_regimes(symbol, [trade_date], bars, regime, volatility, split_adjusted)[trade_date]


def classify_regimes(
    symbol: str, trade_dates: Iterable[date], bars: Sequence[DailyBar], regime: RegimeConfig, volatility: VolatilityConfig,
    split_adjusted: bool = False,
) -> dict[date, RegimeResult]:
    """Several days of one symbol share most of their prices, so the volatility of each window of days is calculated only once."""
    ordered = sorted(bars, key=lambda b: b.day)
    days, prices, needed = [b.day for b in ordered], [float(b.close) for b in ordered], max(regime.min_bars, regime.sma_slow, regime.rsi_period + 1)

    @cache
    def window_volatility(start: int) -> float:
        window = prices[start:start + volatility.window + 1]
        return sample_stdev([math.log(b / a) for a, b in zip(window, window[1:])]) * math.sqrt(TRADING_DAYS)

    def classify(trade_date: date) -> RegimeResult:
        """Use only bars from days before `trade_date`, so nothing the trader could not have known is used."""
        end = bisect_left(days, trade_date)
        start = max(end - regime.lookback, 0)
        closes = prices[start:end]
        if len(closes) < needed:
            return RegimeResult(symbol, trade_date, Regime.UNAVAILABLE, f"The trend needs {needed} daily prices from before the trade")
        if not split_adjusted and any(abs(b / a - 1) >= regime.split_gap for a, b in zip(closes, closes[1:])):
            return RegimeResult(symbol, trade_date, Regime.UNAVAILABLE, "A price jump looks like a stock split, and these prices are not adjusted for splits")
        fast = sum(closes[-regime.sma_fast:]) / regime.sma_fast
        slow = sum(closes[-regime.sma_slow:]) / regime.sma_slow
        rsi = wilder_rsi(closes, regime.rsi_period)
        last = closes[-1]
        if last > slow and fast > slow and rsi > 50:
            label = Regime.BULLISH
        elif last < slow and fast < slow and rsi < 50:
            label = Regime.BEARISH
        else:
            label = Regime.NEUTRAL
        vols = [window_volatility(i) for i in range(start, end - volatility.window)]
        score = vols[-1] if vols else None
        state = (VolatilityState.UNAVAILABLE if score is None
                 else VolatilityState.HIGH if score > volatility.high_multiple * median(vols) else VolatilityState.NORMAL)
        return RegimeResult(symbol, trade_date, label, "", fast, slow, rsi, last, score, state)
    return {day: classify(day) for day in trade_dates}


def alignment(direction: Direction, label: Regime) -> bool | None:
    """True when aligned, False when counter-regime, None when the label gives no direction."""
    if label not in (Regime.BULLISH, Regime.BEARISH):
        return None
    return (direction is Direction.LONG) == (label is Regime.BULLISH)
