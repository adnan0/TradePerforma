"""Deterministic market-regime classification (SRS Section 8.5).

Indicators use floating point because they are not money.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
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


def rolling_volatility(closes: Sequence[float], window: int) -> list[float]:
    returns = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    return [sample_stdev(returns[i - window:i]) * math.sqrt(TRADING_DAYS) for i in range(window, len(returns) + 1)]


def sample_stdev(values: Sequence[float]) -> float:
    """Same measure as `statistics.stdev`, without its exact fractions, which are far slower and not needed here."""
    mean = math.fsum(values) / len(values)
    return math.sqrt(math.fsum((v - mean) ** 2 for v in values) / (len(values) - 1))


def classify_regime(
    symbol: str, trade_date: date, bars: Sequence[DailyBar], regime: RegimeConfig, volatility: VolatilityConfig,
    split_adjusted: bool = False,
) -> RegimeResult:
    """Use only bars from days before `trade_date`, so nothing the trader could not have known is used."""
    history = sorted((b for b in bars if b.day < trade_date), key=lambda b: b.day)[-regime.lookback:]
    if len(history) < max(regime.min_bars, regime.sma_slow, regime.rsi_period + 1):
        return RegimeResult(symbol, trade_date, Regime.UNAVAILABLE, f"Only {len(history)} daily bars before the trade date")
    closes = [float(b.close) for b in history]
    if not split_adjusted and any(abs(b / a - 1) >= regime.split_gap for a, b in zip(closes, closes[1:])):
        return RegimeResult(symbol, trade_date, Regime.UNAVAILABLE, "SUSPECTED_SPLIT")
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
    vols = rolling_volatility(closes, volatility.window)
    score = vols[-1] if vols else None
    state = (VolatilityState.UNAVAILABLE if score is None
             else VolatilityState.HIGH if score > volatility.high_multiple * median(vols) else VolatilityState.NORMAL)
    return RegimeResult(symbol, trade_date, label, "", fast, slow, rsi, last, score, state)


def alignment(direction: Direction, label: Regime) -> bool | None:
    """True when aligned, False when counter-regime, None when the label gives no direction."""
    if label not in (Regime.BULLISH, Regime.BEARISH):
        return None
    return (direction is Direction.LONG) == (label is Regime.BULLISH)
