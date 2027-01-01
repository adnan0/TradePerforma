"""Words and number formats of the screens. Every website reads them here, so that all of them say the same. Nothing in this package knows how a page is drawn."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

DISCLAIMER = "TRADE PERFORMER analyses completed trades in US equities. It does not place orders, predict prices, or give investment advice."
# Names on screen for stored values. Names that users choose, such as strategies and brokers, are shown as they are.
VALUE_TEXT = {
    "PRE": "Pre-market", "REGULAR_OPENING": "Opening", "REGULAR_MIDDAY": "Midday", "REGULAR_CLOSING": "Closing", "POST": "After hours", "OVERNIGHT": "Overnight",
    "PEAK": "Peak hours", "OFF_PEAK": "Off-peak hours", "BULLISH": "Bullish", "BEARISH": "Bearish", "NEUTRAL": "Neutral", "UNAVAILABLE": "Not available",
    "ALGO": "Algorithmic", "MANUAL": "Manual", "MIXED": "Partly algorithmic", "UNKNOWN": "Not recorded", "LONG": "Long", "SHORT": "Short", "INFO": "Info", "WARNING": "Review",
    "COUNTER_REGIME": "Against the market trend", "LOW_RISK_REWARD": "Low risk/reward", "RULE_VIOLATION": "Rule violation", "ANOMALOUS_RESULT": "Unusual result",
    "REPEATED_COUNTER_TREND": "Repeated counter-trend trades", "PREMATURE_EXIT": "Early exit", "FALSE_SIGNAL_PATTERN": "False signal pattern", "POSSIBLE_DRIFT": "Possible strategy drift",
    "OFF_MARKET_PRICE": "Off-market price", "HIGH_SLIPPAGE": "High slippage", "NO_OPENING_TRADE": "No opening trade",
}
WARNING_TEXT = {
    "LOW_SAMPLE": "few trades, so this may change with more data",
    "MISSING_FEES": "gross of fees because some fees are unknown",
    "PARTIAL_COVERAGE": "not available for every trade",
    "PRICE_OUTSIDE_FEED_RANGE": "one or more fills were slightly outside the feed's price range",
    "NO_VOLUME": "the source has no volume",
    "WITHIN_NORMAL": "within the normal range",
    "ABOVE_NORMAL": "above the normal range",
    "BELOW_NORMAL": "better than the normal range",
    "FIXED_SCALE": "no normal range is known for some orders, so they are scored on a fixed scale up to 25 bps",
}


def value_text(value: str | None) -> str:
    """A stored value in words. `ORB-1 / BULLISH` keeps its first part."""
    first, mark, last = (value or "").rpartition(" / ")
    return first + mark + VALUE_TEXT.get(last, last)


def sentence(code: str) -> str:
    return code.replace("_", " ").capitalize()


def local_time(value: datetime | None, zone: str, fmt: str = "%Y-%m-%d %H:%M") -> str:
    return "" if value is None else value.astimezone(ZoneInfo(zone)).strftime(fmt)


def short_time(value: datetime, zone: str, now: datetime) -> str:
    """For example `28 Dec 14:35`. The year is left out as long as there is no doubt about it."""
    local = value.astimezone(ZoneInfo(zone))
    year = "" if timedelta(0) <= now - value < timedelta(days=330) else f" {local.year}"
    return f"{local.day} {local:%b}{year} {local:%H:%M}"


def typeset(text: str) -> str:
    """With a real minus sign in front of a number. A hyphen inside a name or a date stays."""
    return re.sub(r"(?<![\w.-])-(?=\$?\d)", "\u2212", text)


def counted(n: int, word: str = "trade") -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def usd(value: Decimal | None, signed: bool = False) -> str:
    return "N/A" if value is None else f"{'-' if value < 0 else '+' if signed and value > 0 else ''}${abs(value):,.2f}"


def price_text(value: Decimal | None) -> str:
    """A price with two to four decimals, as many as it needs."""
    if value is None:
        return "N/A"
    text = f"{value:,.4f}"
    return "$" + text[:-2] + text[-2:].rstrip("0")


def number_text(value: Decimal) -> str:
    """A quantity without zeros at its end."""
    text = f"{value:,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def duration(minutes: float) -> str:
    """The two largest units, for example `2 h 5 min`."""
    seconds = round(minutes * 60)
    parts = [(seconds // 86400, "d"), (seconds // 3600 % 24, "h"), (seconds // 60 % 60, "min"), (seconds % 60, "s")]
    first = next((i for i, (n, _) in enumerate(parts) if n), 3)
    return " ".join(f"{n} {unit}" for n, unit in parts[first:first + 2] if n) or "0 s"


def format_value(m, signed: bool = False) -> str:
    if m is None or m.value is None:
        return "N/A"
    if m.unit == "USD":
        return usd(m.value, signed)
    return {"%": f"{m.value:.1f}%", "count": f"{m.value:.0f}", "ratio": f"{m.value:.2f}", "bps": f"{m.value:.2f} bps"}.get(m.unit, f"{m.value:.1f}")


# What each figure means (SRS Section 8.4)
MEANING = {
    "total_pnl": "Sum of the P&L of all closed trades.",
    "win_rate": "Profitable trades ÷ all closed trades.",
    "expectancy_per_trade": "Average P&L of one trade: win rate × average win − loss rate × average loss.",
    "payoff_ratio": "Average win ÷ average loss. Above 1 means wins are larger than losses.",
    "max_drawdown": "Largest fall of the cumulative P&L below its earlier peak.",
    "efficiency_score": "Average of entry timing, exit timing, and slippage scores, from 0 to 100. 100 is best.",
    "arrival_slippage_bps": "Average fill price compared with the market price just before the order. 1 bp is 0.01%. A positive number is a cost.",
    "entry_timing_score": "Where the entry price lies between the best (100) and worst (0) price within 30 minutes before and after the fill.",
    "exit_timing_score": "Where the exit price lies between the best (100) and worst (0) price within 30 minutes before and after the fill.",
    "regime_alignment_rate": "Trades in the direction of the daily trend ÷ trades on days with a clear trend.",
    "price_improvement_bps": "How much better the fill was than the limit price. 1 bp is 0.01%.",
    "planned_risk_reward": "Distance from the entry price to the planned target ÷ distance to the planned stop.",
    "expected_cost_bps": "What an order like this usually costs, from the price, the trading volume, and the daily price range of the stock, the order value, the order type, the broker if "
                         "known, and the time of day.",
    "slippage_range_bps": "9 of 10 ordinary fills lie in this range. It is wider when the price moves more, for example just after the open.",
}


def explain(m) -> str:
    """Sample size and warnings for a metric, in words."""
    if m is None:
        return "Not calculated in this run"
    notes = [WARNING_TEXT.get(w, w) for w in m.warnings]
    if m.value is None:
        return "Not available. " + ("; ".join(notes) if m.trade_id else "The data needed for it is missing.")
    base = counted(m.sample_size) if m.unit != "count" else ""
    return ". ".join(x[:1].upper() + x[1:] for x in (base, "; ".join(notes)) if x)
