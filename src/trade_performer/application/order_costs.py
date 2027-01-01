"""The properties of a stock for the order cost model, from its latest prices. Any symbol with prices works, also one that was listed today."""
from __future__ import annotations

from datetime import date, timedelta

from trade_performer.domain.services.order_cost import (
    OrderCostModel,
    StockFigures,
    daily_properties,
    first_day_properties,
)
from trade_performer.domain.services.sessions import MINUTE, SessionClock

from .errors import DataUnavailable
from .ports.market_data import StockPrices

LOOK_BACK = 120                         # Trading days in which the last 20 daily prices are looked for. A stock that hardly trades has no price on many days


def stock_figures(model: OrderCostModel, prices: StockPrices, clock: SessionClock, symbol: str, day: date, price: float | None = None) -> StockFigures | None:
    """For an order on this day, from the prices before it. Without `price`, the order is at the last price. None when there are no prices, or none with volume."""
    try:
        bars = prices.daily_range(symbol, clock.session_offset(day, -LOOK_BACK), day - timedelta(days=1)).bars
    except DataUnavailable:
        bars = []
    found = daily_properties(bars, day)
    if found is None and not bars and (hours := clock.hours(day)):      # Perhaps its first day of trading
        try:
            bars = [b for b in prices.minute_day(symbol, day).bars if hours[0] <= b.start < hours[1]]
        except DataUnavailable:
            return None
        found = first_day_properties(bars, hours[0], max(b.start for b in bars) + MINUTE) if bars else None
    if found is None:
        return None
    last = max((b for b in bars if b.start.date() < day or found[2] == 0), key=lambda b: b.start)
    return model.stock(price or float(last.close), *found)
