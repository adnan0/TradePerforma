"""Slippage beside the expected cost, in words: for the results of a run, of a group, and of one trade."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from trade_performer.domain.services.order_cost import SESSIONS, StockFigures

from .words import usd

# Code in the stored result -> (in a table, in a sentence)
VERDICT_TEXT = {
    "WITHIN_NORMAL": ("Normal", "Within the normal range"),
    "ABOVE_NORMAL": ("Above normal", "Above the normal range"),
    "BELOW_NORMAL": ("Better than normal", "Better than the normal range"),
}
# What a reader has to know about an expected cost: in words for one trade, and for several, where it can concern only some of them
NOTES = {
    "NEW_STOCK": ("Few daily prices are known from before the trade, as for a stock that was listed recently, so its expected cost is less certain",
                  "Some stocks have few daily prices from before the trade, for example because they were listed recently, so their expected cost is less certain"),
    "LARGE_ORDER": ("This order is very large, in USD or compared with the daily trading volume of the stock, so its expected cost is uncertain",
                    "Some orders are very large, in USD or compared with the daily trading volume of the stock, so their expected cost is uncertain"),
    "OTHER_PERIOD": ("The trade is more than six months before or after the months of the broker reports",
                     "Some trades are more than six months before or after the months of the broker reports"),
    "ALGO_ORDER": ("An algorithmic order is compared with one market order of the full size",
                   "Algorithmic orders are compared with one market order of the full size"),
}
LEGEND = "Dot: your slippage. Short line: expected cost. Band: the normal range, where 9 of 10 ordinary fills lie."
SOME_COMPARED = "Only trades with an expected cost are compared here, so the slippage can differ from that of all trades."
NAMES = ("expected_cost_bps", "slippage_range_bps", "excess_slippage_bps", "excess_cost_usd")


@dataclass(frozen=True, slots=True)
class CostCheck:
    """Slippage and what is normal for the same orders, in bps."""
    slippage: float
    expected: float
    low: float
    high: float
    excess_usd: Decimal
    verdict: str
    trades: int
    basis: str
    notes: tuple[str, ...]


def bps(value: float) -> str:
    return f"{round(value, 1) + 0:.1f}"                 # Adding 0 turns -0.0 into 0.0


def verdict(metric) -> str | None:
    """The code of the verdict that is stored with `excess_slippage_bps`."""
    return None if metric is None or metric.value is None else next((w for w in metric.warnings if w in VERDICT_TEXT), None)


def cost_check(metrics: Mapping) -> CostCheck | None:
    """From the stored figures of a run, a group, or a trade. All four cover the same trades, so their slippage is the expected cost plus the excess."""
    expected, half, excess, money = (metrics.get(k) for k in NAMES)
    if any(m is None or m.value is None for m in (expected, half, excess, money)) or not verdict(excess):
        return None
    cost, width = float(expected.value), float(half.value)
    notes = tuple(words[excess.sample_size > 1] for code, words in NOTES.items() if code in expected.warnings)
    return CostCheck(cost + float(excess.value), cost, cost - width, cost + width, money.value, verdict(excess), excess.sample_size, expected.benchmark or "", notes)


def basis_text(c: CostCheck, *first: str) -> str:
    """Where the expected cost comes from, and what limits it."""
    return " ".join(f"{x}." for x in (*first, f"Expected cost from {c.basis}", *c.notes))


def compared(c: CostCheck, fills: str) -> str:
    """Slippage beside what is normal, in sentences. The figures stand between two stars on each side. `fills` is the start, for example `Your fills`."""
    side = "worse" if c.slippage >= 0 else "better"
    return (f"{fills} were **{bps(abs(c.slippage))} bps** {side} than the market price just before the order. Orders like these usually cost **{bps(c.expected)} bps**, and "
            f"**{bps(c.low)} to {bps(c.high)} bps** is normal, because the price moves until the fill. In total they were **{usd(abs(c.excess_usd))}** "
            f"{'more expensive' if c.excess_usd >= 0 else 'cheaper'} than usual.")


def method(basis: str) -> list[str]:
    """How the expected cost of an analysis was calculated, in two paragraphs."""
    return [
        "The expected cost is calculated in the same way for every US stock and fund, because it does not depend on the symbol. The usual spread comes from the price of the "
        "stock, and from its trading volume in USD and its daily price range on the 20 trading days before the trade. A new listing has fewer such days. Their number counts "
        "as well, because the spread of a new listing is usually wider than that of an older stock that trades as much. No spread is below the smallest price step. The model "
        "then calculates which part of the spread such an order usually pays, from its value, its type, the broker, and the time of day. The industry calls this measure "
        "effective over quoted spread (E/Q). A large order also pays for moving the price itself.",
        f"The model learned this from {basis}: monthly execution reports that brokers must publish. How the spread and the price movement change over the day comes "
        "from one-minute prices and quotes of the whole US market. It covers regular trading hours. The expected cost is an average of many orders, not a promise for a "
        "single one."]


def _large(value: float) -> str:
    name, size = next(((n, s) for n, s in ((" billion", 1e9), (" million", 1e6)) if value >= s), ("", 1))
    return f"${value / size:,.1f}{name}" if name else f"${value:,.0f}"


def calculated_from(s: StockFigures) -> str:
    """The properties of the stock behind an expected cost. They are the same for a well-known and for a new symbol."""
    money, wide = _large(s.dollar_volume), f"{s.range_bps / 100:.1f}%"
    if s.days == 0:                                     # The first trading day of a new stock
        known = f"the trading before the order on the same day: {money} traded and a price range of {wide}"
    else:
        known = f"the {'trading day' if s.days == 1 else f'{s.days} trading days'} before the trade: {money} traded a day and a daily price range of {wide}"
    new = " New listings usually have wider spreads than older stocks that trade as much, and this is included." if s.days < SESSIONS else ""
    return f"Calculated from {known}, which give a usual spread of {bps(2 * s.quote_bps)} bps.{new}"
