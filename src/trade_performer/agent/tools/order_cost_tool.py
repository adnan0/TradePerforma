"""The assistant tool for the expected cost of an order, for any listed symbol. It needs no trades of the user and no analysis run."""
from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from trade_performer.application.errors import AppError, DataUnavailable
from trade_performer.application.order_costs import stock_figures
from trade_performer.application.ports.market_data import MarketDataResult
from trade_performer.domain.services.order_cost import SESSIONS, CostEstimate, OrderCostModel, StockFigures
from trade_performer.domain.services.sessions import FULL_DAY
from trade_performer.domain.symbols import canonical_symbol
from trade_performer.infrastructure.market_data.router import MarketDataRouter

EXAMPLE_ORDER = 10_000                          # USD, when the question names no size
OPENS, MOVE_MINUTES = 9 * 60 + 30, 5            # The regular open in New York, in minutes, and the time for which the usual price movement is given
DAY_TIMES = {"09:31": "just after the open", "10:00": "", "12:30": "midday", "15:30": "", "15:55": "just before the close"}
ZONE, REGULAR = "New York time", "09:30 to 16:00 New York time"
NO_BARS = "No bars were returned"              # Reason of the router when a source answers without prices


class OrderCostArgs(BaseModel):
    """What an order in any US-listed stock or ETF usually costs, and how far its price usually moves within 5 minutes, both also at the main times of the
    trading day. Call it for the cost, spread, or slippage to expect from an order, for the reasons why a stock is cheap or expensive to trade, for the cheapest
    or calmest time of day, and for an order that the user describes or pastes. The figures are calculated from the prices and the trading volume of the stock,
    so they also cover new listings and stocks that the user never traded."""
    model_config = ConfigDict(extra="forbid")
    symbol: str = Field(min_length=1, max_length=12, description="Ticker symbol, for example NVDA, BRK.B, BAC.PRL (preferred share), ACHR.WS (warrant), or "
                        "AAC.U (unit).")
    value_usd: float | None = Field(None, gt=0, allow_inf_nan=False, description="Order value in USD. Give this or quantity. Without both, the result is for "
                                    f"a ${EXAMPLE_ORDER:,} order.")
    quantity: float | None = Field(None, gt=0, allow_inf_nan=False, description="Number of shares.")
    order_type: Literal["MARKET", "MARKETABLE_LIMIT"] = Field(
        "MARKET", description="MARKETABLE_LIMIT is a limit order that can be filled at once: a buy limit at or above the ask, or a sell limit at or below the bid.")
    time: str | None = Field(None, pattern=r"^([01]?\d|2[0-3]):[0-5]\d$", description="Time of the order in New York, 24-hour clock, for example 15:30. "
                             "Convert other time zones first; FIX messages use UTC. Leave out when the question names no time.")
    broker: str | None = Field(None, max_length=60, description="The broker, if the question names one.")


# ---- figures as text, so that an answer can quote them as they are
def bps(value: float | Decimal, places: int = 2) -> str:
    return f"{round(value, places) + 0:.{places}f}"             # Adding 0 turns -0.0 into 0.0


def usd(value: float | Decimal) -> str:
    """Amounts of a few cents keep more decimals, because a small order in a liquid stock costs less than a cent."""
    return bps(value, 2 if abs(value) >= 0.1 else 4)


def price(value: float | Decimal) -> str:
    """Two to four decimals, as many as it needs."""
    text = f"{value:.4f}"
    return text[:-2] + text[-2:].rstrip("0")


def number_of_shares(value: float | Decimal) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _large(value: float) -> str:
    """An amount with three digits, in the words of an answer: $152 million."""
    value = float(f"{value:.3g}")
    size, word = next((x for x in ((1e9, " billion"), (1e6, " million")) if value >= x[0]), (1, ""))
    return f"${value / size:g}{word}" if word else f"${value:,.0f}" if value >= 1 else "less than $1"


def _percent(share: float) -> str:
    return "below 0.01" if share < 0.0001 else f"{100 * share:.0f}" if share >= 0.1 else f"{100 * share:.2g}"


def _zoned(*times: str) -> str:
    return f"{' and '.join(x.zfill(5) for x in times)} {ZONE}"


# ---- parts of the result
def _minute(time: str) -> int | None:
    """The minute of a normal trading day, or None outside regular hours."""
    hours, minutes = map(int, time.split(":"))
    return at if 0 <= (at := hours * 60 + minutes - OPENS) < FULL_DAY else None


def _usual_move(model: OrderCostModel, stock: StockFigures, minute: int | None) -> float:
    """How far the price usually moves within 5 minutes, in bps. The movements of single minutes add up with their squares. Without a minute: on average."""
    if minute is None:
        return stock.move_bps * math.sqrt(MOVE_MINUTES)
    return math.hypot(*(model.usual_move(stock, min(minute + i, FULL_DAY - 1)) for i in range(MOVE_MINUTES)))


def _lowest(times: Sequence[dict], key: str) -> str:
    """The times with the lowest figure, as shown."""
    best = min(Decimal(x[key]) for x in times)
    found = [at for at, x in zip(DAY_TIMES, times) if Decimal(x[key]) == best]
    return "no clear difference between these times" if len(found) == len(times) else _zoned(*found)


def _notes(a: OrderCostArgs, minute: int | None, cost: CostEstimate, stock: StockFigures, share: str, brokers: int) -> list[str]:
    """What the reader has to know about this estimate, in plain words."""
    notes = {
        f"No order size was given, so an order of ${EXAMPLE_ORDER:,} is used as an example.": not (a.value_usd or a.quantity),
        "An order value and a number of shares were given. The number of shares is used.": bool(a.value_usd and a.quantity),
        f"{_zoned(a.time or '')} is outside regular trading hours ({REGULAR}). The broker reports do not cover this time, so the expected cost is the "
        "average over a regular trading day. Outside regular hours, spreads are usually wider.": a.time is not None and minute is None,
        f"The reports do not cover this broker, so the cost is that of a typical broker, the median of the {brokers}.": bool(a.broker) and cost.broker is None,
        f"The estimate rests on {stock.days} of the usual {SESSIONS} daily prices, because the stock was listed recently or hardly trades, so it is less certain.":
            cost.new_stock and stock.days > 0,
        "This is the first trading day of this stock. Its trading volume and price range are those since the open, not of a whole day, so the estimate is less "
        "certain.": stock.days == 0,
        "This order is very large compared with those in the broker reports, in USD or as a share of the daily trading volume, so its cost is uncertain. It is "
        f"{'' if share.startswith('below') else 'about '}{share}% of the {'usual daily trading volume of this stock' if stock.days else 'trading volume of this stock so far today'}. "
        "The estimate is for one order that is sent at once. "
        "If the order is split over the day, its first parts can move the price for the later ones. The reports do not show this, so the cost can be higher.":
            cost.unusual_size,
        "This holds for a limit order that is filled at once. A limit order that waits for its price has no expected cost, and it may never be filled.":
            a.order_type == "MARKETABLE_LIMIT",
        "A negative cost means that orders were on average filled at a better price than the midpoint between bid and ask.": cost.lowest_bps < 0}
    return [text for text, applies in notes.items() if applies]


class _Prices:
    """The router for one question. It keeps the last answer, because the result also says where the price comes from, and the reasons why there are no prices."""

    def __init__(self, router: MarketDataRouter):
        self._router, self.answer, self.reasons = router, None, []

    def _ask(self, request, *args) -> MarketDataResult:
        try:
            self.answer = request(*args)
        except DataUnavailable as exc:
            self.reasons += [x for x in exc.reasons if x not in self.reasons]
            raise
        return self.answer

    def daily_range(self, *args) -> MarketDataResult:
        return self._ask(self._router.daily_range, *args)

    def minute_day(self, *args) -> MarketDataResult:
        return self._ask(self._router.minute_day, *args)


def _stock(model: OrderCostModel, router: MarketDataRouter, symbol: str) -> tuple[StockFigures, str | None]:
    """The figures of the stock, and in words where its price comes from. None instead of words when the source does not allow the price on screen."""
    prices, today = _Prices(router), datetime.now(router.clock.tz).date()
    stock = stock_figures(model, prices, router.clock, symbol, today)
    if stock is None and prices.answer:
        raise AppError(f"There are not enough prices with a trading volume to calculate the expected cost of an order in {symbol}.", "TOO_FEW_PRICES")
    if stock is None and any(NO_BARS in x for x in prices.reasons):                 # A source could be asked, and it does not know the symbol
        raise AppError(f"No prices were found for {symbol}. The symbol may be wrong, or it is not traded in the US.", "UNKNOWN_SYMBOL")
    if stock is None:
        raise DataUnavailable(f"The prices of {symbol} are not available, so the expected cost of an order cannot be calculated.", prices.reasons)
    if not prices.answer.display_allowed:
        return stock, None
    return stock, f"last daily close, {max(b.start for b in prices.answer.bars).date()}" if stock.days else "last price today, the first trading day"


def estimate_order(a: OrderCostArgs, model: OrderCostModel | None, router: MarketDataRouter) -> dict:
    """The result for the assistant."""
    if model is None:
        raise AppError("Expected order costs are not available in this installation.", "NOT_AVAILABLE")
    symbol = canonical_symbol(a.symbol)
    stock, price_from = _stock(model, router, symbol)
    value = a.quantity * stock.price if a.quantity else a.value_usd or EXAMPLE_ORDER
    shares, share_of_volume = a.quantity or value / stock.price, _percent(value / stock.dollar_volume)

    def cost_at(minute: int | None) -> CostEstimate:
        return model.expected_cost(stock, value, shares, market=a.order_type == "MARKET", broker=a.broker, position=minute)

    def figures(cost: CostEstimate, minute: int | None) -> dict:
        move = _usual_move(model, stock, minute)
        return {"cost_bps": bps(cost.bps), "cost_usd": usd(value * cost.bps / 10_000), "lowest_broker_bps": bps(cost.lowest_bps),
                "highest_broker_bps": bps(cost.highest_bps), "usual_move_5_minutes_bps": bps(move, 1), "usual_move_5_minutes_usd": usd(value * move / 10_000)}

    minute = None if a.time is None else _minute(a.time)
    cost = cost_at(minute)
    times = [{"time": _zoned(at), **({"when": when} if when else {}), **figures(cost_at(_minute(at)), _minute(at))} for at, when in DAY_TIMES.items()]
    volume, daily_range, part = (("usual_daily_volume", "usual_daily_range_bps", "order_percent_of_daily_volume") if stock.days else
                                 ("volume_so_far_today", "range_so_far_today_bps", "order_percent_of_volume_so_far_today"))      # The first trading day
    # Order value and number of shares together would give away a price that must not be shown
    size = {"value_usd": f"{value:.2f}" if price_from or not a.quantity else None, "shares": number_of_shares(shares) if price_from or a.quantity else None}
    return {
        "symbol": symbol,
        "order": {"type": "market order" if a.order_type == "MARKET" else "limit order that can be filled at once", **size,
                  "broker": cost.broker or f"typical broker (median of the {model.brokers} brokers in the reports)"},
        "expected_cost": {"time": "average over the trading day" if minute is None else _zoned(a.time), **figures(cost, minute),
                          "lowest_broker_usd": usd(value * cost.lowest_bps / 10_000), "highest_broker_usd": usd(value * cost.highest_bps / 10_000),
                          "uncertainty_bps": bps(cost.error_bps)},
        "calculated_from": {"price_usd": price(stock.price) if price_from else None,
                            "price_from": price_from or "The source of this price does not allow it to be shown.",
                            volume: _large(stock.dollar_volume), daily_range: bps(stock.range_bps, 0),
                            "usual_spread_bps": bps(2 * stock.quote_bps), "trading_days_used": stock.days, part: share_of_volume},
        "times_of_day": times,
        "cheapest_time": _lowest(times, "cost_bps"),
        "calmest_time": _lowest(times, "usual_move_5_minutes_bps"),
        "basis": f"{model.source}, {model.period}. These brokers serve private investors. From the reports, a model learned what orders cost in stocks with a given price, "
                 "trading volume, daily range, spread, and time since the listing, so every stock is treated in the same way. How cost and price movement change during "
                 "the day comes from one-minute prices and quotes of the whole US market.",
        "meaning": "The cost is what such an order usually loses against the midpoint between bid and ask: an average of many orders in regular trading hours "
                   f"({REGULAR}), not a promise for a single order. An order that pays the full quoted price loses half of usual_spread_bps. 9 of 10 averages in the "
                   "reports lie within uncertainty_bps of the estimate. Commissions and fees are not included. 1 bp is 0.01%, or $1 per $10,000. The usual move is the "
                   "average size of the price change within 5 minutes, up or down. The trading volume is in USD.",
        "notes": _notes(a, minute, cost, stock, share_of_volume, model.brokers)}
