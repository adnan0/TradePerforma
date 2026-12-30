"""Learn how far prices move and how wide the spread is at every time of the trading day, for any US stock.

Usage: python scripts/train_day_pattern.py [--check] [--track NAME]        (--check writes no file, --track records the result in MLflow)

Reads the prices and quotes of scripts/collect_prices.py and the cost model of scripts/train_cost_model.py, and writes data/models/order_cost/day_pattern.json:
averages over many stocks, no prices and no symbols. Every figure of a stock is calculated from its price and from its trading volume and price range on the 20
trading days before, so the result also fits a stock that is listed tomorrow. Everything is learned on August to October 2026 and tested on November and
December, once with the same stocks and once with stocks that were hidden from the learning. The width of the normal range is set with invented orders: a
random moment, the last one-minute price before it, and a fill at the real bid and ask some seconds or minutes later.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from trade_performer.domain.services.order_cost import CostEstimate, OrderCostModel, OrderToPrice, StockFigures
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.infrastructure.config.settings import ROOT

PRICES, MODEL = ROOT / "data" / "external" / "training_material" / "prices", ROOT / "data" / "models" / "order_cost"
TEST_FROM = date(2026, 11, 1)           # Everything before is for learning
DAY = 390                               # Minutes of a full trading day
# Start of each step, in minutes after the open. At 15:50 and 15:55 New York time orders for the closing auction become known, and prices jump
MOVE_STEPS = (0, 1, 2, 3, 4, 5, 7, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 300, 330, 345, 360, 375, 380, 381, 384, 385, 386, 389)
SPREAD_STEPS = (0, 1, 2, 3, 5, 7, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 300, 330, 360, 375, 385)
MINUTES = tuple(sorted({*MOVE_STEPS, *SPREAD_STEPS}))
MAX_GAP, WINDOW, MIN_LOCAL, MAX_AGE = 5, 30, 10, 5      # Minutes; at least ten values; the reference price is at most five minutes old, as in the app
SESSIONS, LOWEST_RANGE, FIRST_BARS = 20, 10.0, 10       # Properties of a stock, as in the app: over 20 trading days; on its first day at least ten minutes
PROPERTIES = ["price", "dollar_volume", "range_bps", "days"]
SIZES = ("log_price", "log_dollar_volume", "log_range_bps")
BANDS = (20, 50, 100, 200, DAY)         # Minutes of a day with a usable price change: from quiet stocks to those that trade every minute
MIN_VALUES = 100                        # From this number of values on, a day shows well how much a stock moves
MIDDAY = 120, 300                       # Minutes after the open: 11:30 to 14:30 New York time
HIDDEN_ROUNDS = 5                       # Each stock is hidden in one of five rounds
ORDER_USD = 10_000                      # Size of the invented orders
# Prices move the same way through the day in every kind of stock. A spread of one price step (one cent) cannot become narrower, so it changes less. With
# calculated spreads, 1.5 cents separates these stocks as well as their real quotes do. More classes were not better on days that were left out
MOVE_CLASS = {"name": "all stocks", "max_spread_cents": None, "max_quote_bps": None}
SPREAD_CLASSES = [{"name": "one cent", "max_spread_cents": 1.5, "max_quote_bps": None}, {"name": "wider", "max_spread_cents": None, "max_quote_bps": None}]


# ---- the time of day
def position(minute, length=DAY):
    """Place in a full trading day: minutes after the open, in the last hour counted from the close, so that short days fit as well."""
    minute = np.floor(np.asarray(minute, dtype="float64"))
    return np.where(length - minute <= 60, DAY - (length - minute), np.minimum(minute, DAY - 61)).astype("int64")


def step_of(places, steps):
    return np.searchsorted(steps, places, side="right") - 1


def lengths(steps) -> np.ndarray:
    return np.diff([*steps, DAY])


def by_minute(factors, steps) -> np.ndarray:
    """One factor for each of the 390 minutes."""
    return np.asarray(factors, dtype="float64")[..., step_of(np.arange(DAY), steps)]


# ---- the properties of a stock
def properties(daily: pd.DataFrame) -> pd.DataFrame:
    """What was known about a stock before each of its trading days: medians over its last 20 daily bars (only days with trades). Index: day, symbol."""
    d = daily.sort_values(["symbol", "day"], ignore_index=True)
    figures = pd.DataFrame({"dollar_volume": d.close * d.volume, "range_bps": (d.high - d.low) / d.close * 1e4})
    before = figures.groupby(d.symbol, sort=False).rolling(SESSIONS, min_periods=1).median().droplevel(0).groupby(d.symbol, sort=False).shift(1)
    table = before.assign(range_bps=before.range_bps.clip(lower=LOWEST_RANGE), days=d.groupby("symbol").cumcount().clip(upper=SESSIONS), day=d.day, symbol=d.symbol)
    return table[table.days > 0].set_index(["day", "symbol"])


def first_day_properties(minute: np.ndarray, high: np.ndarray, low: np.ndarray, close: np.ndarray, volume: np.ndarray, order_minute: float) -> tuple[float, float] | None:
    """(dollar_volume, range_bps) on the first trading day: what was traded and how far the price went in the minutes that ended before the order. Not projected
    to a whole day, because most of the trading comes in the first minutes after a listing."""
    n = int(np.searchsorted(minute, order_minute - 1, side="right"))
    if n < FIRST_BARS:
        return None
    return float((close[:n] * volume[:n]).sum()), max(float((high[:n].max() - low[:n].min()) / close[n - 1] * 1e4), LOWEST_RANGE)


# ---- movement
def minute_moves(symbol: np.ndarray, minute: np.ndarray, opened: np.ndarray, close: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(change of the price in bps, usable) for the bars of one day, sorted by symbol and minute. The change is counted from the close before, in the first
    minute from the open, and divided by the root of the gap when minutes without trades lie between."""
    same = np.r_[False, symbol[1:] == symbol[:-1]]
    gap = np.where(same, minute - np.r_[0, minute[:-1]], 1)
    log_close = np.log(close)
    change = np.where(same, log_close - np.r_[0.0, log_close[:-1]], log_close - np.log(opened))
    return np.abs(change) * 1e4 / np.sqrt(gap), np.where(same, gap <= MAX_GAP, minute == 0)


def relative(average: pd.DataFrame, weights) -> pd.DataFrame:
    """Rows are stocks, columns the steps of the day: each stock relative to its own weighted average over the day."""
    return average.div((average * weights).sum(axis=1) / np.sum(weights, axis=-1), axis=0)


def day_factors(average: pd.DataFrame, weights) -> np.ndarray:
    """The typical stock: mean over the stocks of their relative day, scaled so that the weighted average over the day is exactly 1."""
    mean = relative(average, weights).mean().to_numpy()
    typical = np.mean(np.atleast_2d(weights), axis=0)
    return mean * typical.sum() / (mean * typical).sum()


def log_sizes(stocks: pd.DataFrame) -> np.ndarray:
    return np.log(stocks[["price", "dollar_volume", "range_bps"]].to_numpy("float64"))


def fit_logs(x: np.ndarray, y: np.ndarray, weight: np.ndarray | None = None, rounds: int = 20) -> np.ndarray:
    """Linear model in logs that single odd stocks cannot bend (Huber weights). First value: the intercept."""
    a, own = np.column_stack([np.ones(len(x)), x]), np.ones(len(x)) if weight is None else weight
    trust = np.ones(len(x))
    for _ in range(rounds):
        root = np.sqrt(trust * own)
        solution = np.linalg.lstsq(a * root[:, None], y * root, rcond=None)[0]
        rest = np.abs(y - a @ solution)
        limit = 1.345 * max(np.median(rest) / 0.6745, 1e-9)
        trust = np.minimum(1.0, limit / np.maximum(rest, 1e-12))
    return solution


def learn_line(stocks: pd.DataFrame) -> np.ndarray:
    """Usual movement from price, trading volume, and price range. Quiet and busy stocks have the same weight in total: a quiet stock needs the line most,
    because it has too few prices around an order to measure the movement there. stocks: with move_bps and values (minutes behind it)."""
    use = stocks[(stocks["values"] >= BANDS[0]) & (stocks.move_bps > 0)]
    band = np.digitize(use["values"], BANDS)
    return fit_logs(log_sizes(use), np.log(use.move_bps.to_numpy("float64")), len(use) / np.bincount(band)[band])


def usual_moves(stocks: pd.DataFrame, line: np.ndarray) -> np.ndarray:
    return np.exp(line[0] + log_sizes(stocks) @ line[1:])


# ---- spread
def clean_quotes(quotes: pd.DataFrame, widest: float = 10.0) -> tuple[pd.DataFrame, dict[str, int]]:
    """Quotes with a real bid and ask, with the middle and half of the spread in bps, and how many were left out and why. Absurdly wide: half of the
    spread is more than `widest` times the usual one of the stock in the same part of the day."""
    bid, ask = quotes.bid, quotes.ask
    one_sided, crossed, locked = (bid <= 0) | (ask <= 0), ask < bid, ask == bid
    q = quotes[~(one_sided | crossed | locked)].copy()
    q["middle"] = (q.bid + q.ask) / 2
    q["half_bps"] = (q.ask - q.bid) / 2 / q.middle * 1e4
    q["part"] = np.select([q.place < 5, q.place < 30, q.place >= 360], [0, 1, 3], 2)
    usual = q.groupby(["symbol", "part"], observed=True).half_bps.transform("median")
    absurd = q.half_bps > widest * usual
    counts = {"all": len(quotes), "one_sided": int(one_sided.sum()), "crossed": int((crossed & ~one_sided).sum()), "locked": int((locked & ~one_sided).sum()),
              "absurdly_wide": int(absurd.sum())}
    return q[~absurd].drop(columns="part"), counts


def spread_cents(quote_bps, price):
    return 2 * np.asarray(quote_bps, dtype="float64") / 1e4 * np.asarray(price, dtype="float64") * 100


def class_of(classes: list[dict], quote_bps, price) -> np.ndarray:
    """Number of the first class whose limits a stock meets."""
    quote_bps, cents = np.asarray(quote_bps, dtype="float64"), spread_cents(quote_bps, price)
    fits = [(cents <= (np.inf if c["max_spread_cents"] is None else c["max_spread_cents"]))
            & (quote_bps <= (np.inf if c["max_quote_bps"] is None else c["max_quote_bps"])) for c in classes]
    return np.argmax([*fits[:-1], np.ones_like(quote_bps, dtype=bool)], axis=0)


# ---- the normal range
def variance_clock(factors: np.ndarray, length: int = DAY) -> np.ndarray:
    """Sum of the squared factors from the open up to each full minute of a day with `length` minutes. Between two minutes it grows evenly."""
    return np.r_[0.0, np.cumsum(factors[position(np.arange(length), length)] ** 2)]


def order_variance(clock: np.ndarray, start: np.ndarray, times: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """sum_i sum_j w_i w_j V(min(tau_i, tau_j)) for a usual move of 1 bps: `times` and `weights` have one column per fill, times in minutes after the open."""
    at = np.arange(len(clock))
    grown = np.interp(times, at, clock) - np.interp(start, at, clock)[:, None]
    return np.einsum("ni,nj,nij->n", weights, weights, np.minimum(grown[:, :, None], grown[:, None, :]))


def usual_move(move_bps, local_bps, local_weight: float) -> np.ndarray:
    """Movement in an average minute: the calculated one of the stock mixed with the one measured around the order, if there is one."""
    move_bps, local_bps = np.asarray(move_bps, dtype="float64"), np.asarray(local_bps, dtype="float64")
    return np.where(np.isnan(local_bps), move_bps, move_bps ** (1 - local_weight) * local_bps ** local_weight)


def half_width(range_90: float, bounce: float, move: np.ndarray, variance: np.ndarray, quote: np.ndarray, cost_error: np.ndarray | float = 0.0) -> np.ndarray:
    """The normal range is the expected cost plus and minus this. The range on the screen also has the uncertainty of the expected cost, `cost_error`."""
    return np.sqrt(range_90 ** 2 * move ** 2 * variance + (bounce * quote) ** 2 + cost_error ** 2)


def range_loss(excess: np.ndarray, width: np.ndarray, share: float = 0.9) -> float:
    """Smallest when `share` of the orders lie inside their range and the range is as narrow as possible. In logs, so every stock counts the same."""
    d = np.log(np.maximum(np.abs(excess), 1e-3)) - np.log(width)
    return float(np.mean(np.where(d > 0, share * d, (share - 1) * d)))


# ---- reading the collected prices
def day_files(folder: str) -> list[tuple[date, Path]]:
    return [(date.fromisoformat(f.stem), f) for f in sorted((PRICES / folder).glob("*.parquet"))]


def minutes_of(clock: SessionClock, day: date) -> int:
    opened, closed = clock.hours(day)
    return int((closed - opened).total_seconds() // 60)


def read_moves(clock: SessionClock) -> pd.DataFrame:
    """The chosen stocks, one row per minute with a price: symbol, day, place in the day, movement in bps (NaN when not usable), number of trades."""
    parts = []
    for day, path in day_files("minutes"):
        b = pd.read_parquet(path)
        move, ok = minute_moves(b.symbol.cat.codes.to_numpy(), b.minute.to_numpy(), b.open.to_numpy("float64"), b.close.to_numpy("float64"))
        parts.append(pd.DataFrame({"symbol": b.symbol.astype(str), "day": pd.Timestamp(day), "place": position(b.minute.to_numpy(), minutes_of(clock, day)).astype("int16"),
                                   "move": np.where(ok, move, np.nan).astype("float32"), "trades": b.trades}))
    return pd.concat(parts, ignore_index=True).astype({"symbol": "category"})


def read_market(clock: SessionClock, folder: str = "market_minutes") -> pd.DataFrame:
    """Every listed symbol, one row per day: average price, sum of the movements, and in the columns 0, 1, ... from how many minutes of each step they are."""
    parts, size = [], len(MOVE_STEPS)
    for day, path in day_files(folder):
        b = pd.read_parquet(path)
        code, names = b.symbol.cat.codes.to_numpy().astype("int64"), b.symbol.cat.categories.astype(str)
        minute, close = b.minute.to_numpy(), b.close.to_numpy("float64")
        move, ok = minute_moves(code, minute, b.open.to_numpy("float64"), close)
        step = step_of(position(minute, minutes_of(clock, day)), MOVE_STEPS)
        counts = np.bincount(code[ok] * size + step[ok], minlength=len(names) * size).reshape(len(names), size)
        parts.append(pd.DataFrame(counts).assign(symbol=names, day=pd.Timestamp(day), total=np.bincount(code[ok], move[ok], len(names)), values=counts.sum(axis=1),
                                                 price=np.bincount(code, close, len(names)) / np.maximum(np.bincount(code, minlength=len(names)), 1)))
    table = pd.concat(parts, ignore_index=True)
    return table[table.price > 0]


def measured(market: pd.DataFrame, move: np.ndarray) -> np.ndarray:
    """Movement in an average minute of the day in bps. Every minute counts with the factor of its time of day, because quiet stocks trade mostly near the open
    and the close, when prices move more; for a stock that trades every minute this is exactly the plain average."""
    expected = market[list(range(len(MOVE_STEPS)))].to_numpy() @ move[list(MOVE_STEPS)]
    return np.divide(market.total.to_numpy(), expected, out=np.zeros(len(market)), where=expected > 0)


def read_quotes(clock: SessionClock, folder: str = "quotes") -> pd.DataFrame:
    parts = []
    for day, path in day_files(folder):
        q, length = pd.read_parquet(path), minutes_of(clock, day)
        parts.append(q.assign(day=pd.Timestamp(day), length=length, place=position(q.second / 60, length)))
    return pd.concat(parts, ignore_index=True)


# ---- invented orders on real prices
FILL_KINDS = {"seconds": (0,), "one minute": (1,), "minutes": (2,), "several fills": (0, 1, 2)}


def day_matrix(bars: pd.DataFrame, symbols: pd.Index, length: int) -> np.ndarray:
    """Closing price of each minute, one row per symbol; NaN in minutes without a trade."""
    row = symbols.get_indexer(bars.symbol.astype(str))
    table = np.full((len(symbols), length), np.nan)
    table[row[row >= 0], bars.minute.to_numpy()[row >= 0]] = bars.close.to_numpy("float64")[row >= 0]
    return table


def last_bar(close: np.ndarray) -> np.ndarray:
    """For every minute the number of the latest minute with a trade up to it, -1 before the first."""
    at = np.where(np.isnan(close), -1, np.arange(close.shape[1]))
    return np.maximum.accumulate(at, axis=1)


def reference_prices(close: np.ndarray, order_minute: float) -> tuple[np.ndarray, np.ndarray]:
    """(price, time) of the close of the last completed one-minute bar before an order, in minutes after the open. NaN when it is too old or missing."""
    latest = int(np.floor(order_minute)) - 1
    if latest < 0:
        return np.full(len(close), np.nan), np.full(len(close), np.nan)
    bar = last_bar(close[:, :latest + 1])[:, -1]
    ok = (bar >= 0) & (order_minute - (bar + 1) <= MAX_AGE)
    return np.where(ok, close[np.arange(len(close)), np.maximum(bar, 0)], np.nan), np.where(ok, bar + 1.0, np.nan)


def local_moves(close: np.ndarray, factors: np.ndarray, order_minute: float) -> np.ndarray:
    """Average movement per minute in the half hour before and after an order, each minute divided by its factor. NaN with fewer than ten values.
    `factors`: one for each minute of this day."""
    low, high = max(int(np.ceil(order_minute - WINDOW)), 0), min(int(np.ceil(order_minute + WINDOW)), close.shape[1])
    part = close[:, low:high]
    bar = last_bar(part)
    before = np.c_[np.full(len(part), -1), bar[:, :-1]]
    with np.errstate(invalid="ignore"):
        gap = np.arange(part.shape[1]) - before
        change = np.abs(np.log(part) - np.log(np.take_along_axis(part, np.maximum(before, 0), axis=1))) * 1e4 / np.sqrt(gap) / factors[low:high]
        change[(before < 0) | (gap > MAX_GAP)] = np.nan
    count = (~np.isnan(change)).sum(axis=1)
    return np.where(count >= MIN_LOCAL, np.nansum(change, axis=1) / np.maximum(count, 1), np.nan)


@dataclass(frozen=True)
class Learned:
    """What a round has learned: one factor for each minute of a full day (spread: one row per class), and the line for the usual movement."""
    move: np.ndarray
    spread: np.ndarray
    line: np.ndarray


def measure_orders(close: np.ndarray, stocks: pd.DataFrame, x: Learned, minute: float, times: np.ndarray, prices: np.ndarray, weights: np.ndarray, side: np.ndarray) -> dict[str, np.ndarray]:
    """One order per stock, all sent at the same `minute` after the open: its slippage, and everything its normal range is made of, as columns of a table.
    Orders without a reference price or without the price of a fill are left out. A test compares this with the calculation of the app.

    close: `day_matrix`. stocks: one row per row of `close`, index symbol, with price, dollar_volume, range_bps, days, quote_bps (half of the usual spread),
    and cost_share (usual cost as a part of it). times, prices, weights: one column per fill; the weights are shares of the quantity."""
    length = close.shape[1]
    reference, start = reference_prices(close, minute)
    paid = (weights * prices).sum(axis=1)
    ok = ~np.isnan(paid) & ~np.isnan(start)
    s, close, reference, start, times, side, paid, values = (a[ok] for a in (stocks, close, reference, start, times, side, paid, weights * prices / paid[:, None]))
    first = times.min(axis=1)
    place = position(first, length)
    quote = s.quote_bps.to_numpy() * x.spread[class_of(SPREAD_CLASSES, s.quote_bps, s.price), place]
    slippage = side * (paid - reference) / reference * 1e4
    return {"symbol": s.index.to_numpy(dtype=object), "place": place, "waited": first - start, "slippage": slippage, "excess": slippage - s.cost_share.to_numpy() * quote,
            "variance": order_variance(variance_clock(x.move, length), start, times, values), "quote": quote,
            "local_bps": local_moves(close, x.move[position(np.arange(length), length)], minute), "move_bps": usual_moves(s, x.line), **{c: s[c].to_numpy() for c in PROPERTIES}}


def replay(quotes: pd.DataFrame, stocks_at: Callable[[pd.Timestamp, float], pd.DataFrame], x: Learned, folder: str = "minutes", seed: int = 5) -> pd.DataFrame:
    """One row per invented order: how far its price was from the expected cost, and everything the normal range is made of.

    quotes: clean quotes with the columns of collect_prices.py. stocks_at(day, minute): what is known about the stocks at the time of an order, see
    `measure_orders`. The price of a fill lies between the middle and the real bid or ask at that moment. Which part of this way it pays is random, and on average
    it is the usual part of the stock. Buys and sells are mixed."""
    rng, parts = np.random.default_rng(seed), []
    for day, q in quotes.groupby("day"):
        bars, length = pd.read_parquet(PRICES / folder / f"{day:%Y-%m-%d}.parquet"), int(q.length.iloc[0])
        names = pd.Index(sorted(set(bars.symbol.astype(str)) & set(q.symbol)))
        close = day_matrix(bars, names, length)
        at = q.order.to_numpy(), names.get_indexer(q.symbol), q.fill.to_numpy()                 # A table for each value: orders, stocks, fills
        ok, tables = at[1] >= 0, {c: np.full((at[0].max() + 1, len(names), 3), np.nan) for c in ("second", "middle", "half_bps")}
        for c, table in tables.items():
            table[tuple(i[ok] for i in at)] = q[c].to_numpy()[ok]
        for order, second in q.drop_duplicates("order").sort_values("order")[["order", "order_second"]].itertuples(index=False):
            s = stocks_at(day, second / 60)
            row = names.get_indexer(s.index)
            s, row = s[row >= 0], row[row >= 0]
            usual = s.cost_share.to_numpy()[:, None]
            least, most = np.maximum(0, 2 * usual - 1), np.minimum(1, 2 * usual)                # The usual part lies in the middle between them
            for name, fills in FILL_KINDS.items():
                times, middle, half = (tables[c][order][row][:, list(fills)] for c in ("second", "middle", "half_bps"))
                weights, side = rng.dirichlet(np.ones(len(fills)), len(s)), rng.choice([-1.0, 1.0], len(s))
                prices = middle * (1 + side[:, None] * rng.uniform(least, most, middle.shape) * half / 1e4)
                found = measure_orders(close[row], s, x, second / 60, times / 60, prices, weights, side)
                parts.append({**found, "day": np.full(len(found["place"]), day), "kind": np.full(len(found["place"]), name, dtype=object)})
    return pd.DataFrame({c: np.concatenate([p[c] for p in parts]) for c in parts[0]})


def fit_range(orders: pd.DataFrame) -> dict[str, float]:
    """local_weight, range_90, and bounce that hold 90% of the orders with the narrowest ranges. The uncertainty of the expected cost is left out: it is small beside
    the movement of the price, and so a new error line in the cost model does not change these three numbers."""
    from scipy.optimize import minimize

    excess, variance, quote = (orders[c].to_numpy() for c in ("excess", "variance", "quote"))

    def loss(p: np.ndarray) -> float:
        return range_loss(excess, half_width(np.exp(p[1]), np.exp(p[2]), usual_move(orders.move_bps, orders.local_bps, 1 / (1 + np.exp(-p[0]))), variance, quote))
    best = minimize(loss, [1.5, np.log(2.2), 0.0], method="Nelder-Mead", options={"xatol": 1e-3, "fatol": 1e-7}).x        # Other starts lead to the same place
    return {"local_weight": round(float(1 / (1 + np.exp(-best[0]))), 2), "range_90": round(float(np.exp(best[1])), 2), "bounce": round(float(np.exp(best[2])), 2)}


def cost_errors(orders: pd.DataFrame, model: OrderCostModel) -> np.ndarray:
    """How far the expected cost of each invented order can be wrong, in bps."""
    return np.array([c.error_bps for c in app_costs(orders, model, orders.place.tolist())[1]])


def with_inside(orders: pd.DataFrame, p: dict[str, float], model: OrderCostModel) -> pd.DataFrame:
    """Whether each order is inside its range. `inside`: movement and spread alone. `inside_shown`: the range on the screen, with the uncertainty of the cost."""
    move, excess = usual_move(orders.move_bps, orders.local_bps, p["local_weight"]), np.abs(orders.excess.to_numpy())
    alone, shown = (half_width(p["range_90"], p["bounce"], move, orders.variance.to_numpy(), orders.quote.to_numpy(), error) for error in (0.0, cost_errors(orders, model)))
    return orders.assign(inside=excess <= alone, inside_shown=excess <= shown)


# ---- learning
def by_step(table: pd.DataFrame, value: str, steps, how: str = "mean") -> pd.DataFrame:
    """Rows: stocks, columns: steps of the day."""
    step = pd.Series(step_of(table.place.to_numpy(), steps), index=table.index, name="step")
    return table.groupby(["symbol", step], observed=True)[value].agg(how).unstack().reindex(columns=range(len(steps)))


def learn_classes(average: pd.DataFrame, weights: pd.DataFrame | np.ndarray, kind: pd.Series, count: int) -> np.ndarray:
    """Factors of every class, one row per class. A step without a value takes one between its neighbours; stocks with more than a few such steps are left out."""
    full = average[average.notna().mean(axis=1) >= 0.8].interpolate(axis=1, limit_direction="both")
    w = weights if isinstance(weights, np.ndarray) else weights.loc[full.index].to_numpy()
    of = kind.reindex(full.index).to_numpy()
    return np.array([day_factors(full[of == k], w if w.ndim == 1 else w[of == k]) for k in range(count)])


@dataclass(frozen=True)
class Averages:
    """The prices before TEST_FROM summed up by stock, so that it takes no time to learn again without some of the stocks."""
    move: pd.DataFrame          # Rows: stocks, columns: steps of the day. Average movement
    spread: pd.DataFrame        # The same for half of the spread
    trades: pd.DataFrame        # Part of a day's trades in each step
    kind: pd.Series             # Class of each stock for the spread
    market: pd.DataFrame        # Every listed symbol on some days, see `read_market`, with its properties

    def learn(self, hidden: Collection[str] = ()) -> Learned:
        average, half, market = self.move[~self.move.index.isin(hidden)], self.spread[~self.spread.index.isin(hidden)], self.market[~self.market.symbol.isin(hidden)]
        move = by_minute(np.round(learn_classes(average, lengths(MOVE_STEPS), pd.Series(0, index=average.index), 1)[0], 3), MOVE_STEPS)
        spread = by_minute(np.round(learn_classes(half, self.trades, self.kind, len(SPREAD_CLASSES)), 3), SPREAD_STEPS)
        return Learned(move, spread, np.round(learn_line(market.assign(move_bps=measured(market, move))), 4))


def app_costs(stocks: pd.DataFrame, model: OrderCostModel, places: Collection[int | None]) -> tuple[list[StockFigures], list[CostEstimate]]:
    """What the app calculates from the properties of each stock, for an order of ORDER_USD at an unknown broker at this place in the day (None: all day)."""
    figures = model.stocks(list(stocks[PROPERTIES].itertuples(index=False, name=None)))
    return figures, model.expected_costs([OrderToPrice(f, ORDER_USD, ORDER_USD / f.price, position=p) for f, p in zip(figures, places, strict=True)])


def with_costs(stocks: pd.DataFrame, model: OrderCostModel) -> pd.DataFrame:
    """Adds half of the usual spread, and which part of it an order usually pays."""
    figures, costs = app_costs(stocks, model, [None] * len(stocks))
    quote = np.array([f.quote_bps for f in figures])
    return stocks.assign(quote_bps=quote, cost_share=np.clip(np.array([c.bps for c in costs]) / quote, 0, 1))


# ---- tests
def pattern_errors(rows: pd.DataFrame, value: str, steps, factors: np.ndarray, kind: pd.Series, weights) -> dict[str, float]:
    """How well the pattern fits days it has not seen. `factor`: average difference between the factors and those of the new days, in percent. `single`: how
    much smaller the error of the expected value of one minute (or one quote) is than with the same value all day, in percent."""
    new = learn_classes(by_step(rows, value, steps), weights, kind, len(factors))
    share = np.asarray(weights if isinstance(weights, np.ndarray) else weights.mean().to_numpy(), dtype="float64")
    off = float((np.abs(new / factors - 1) * share).sum() / share.sum() / len(factors))
    k = kind.reindex(rows.symbol).to_numpy()
    ok = ~np.isnan(k) & rows[value].notna().to_numpy()
    r, f = rows[ok], factors[k[ok].astype(int), step_of(rows.place.to_numpy()[ok], steps)]
    x, groups = r[value].to_numpy("float64"), [r.symbol.astype(str).to_numpy(), r.day.to_numpy()]
    flat, level = (pd.Series(v).groupby(groups).transform("mean").to_numpy() for v in (x, x / f))
    return {"factor": 100 * off, "single": 100 * (1 - np.abs(x - level * f).mean() / np.abs(x - flat).mean())}


def shares_inside(orders: pd.DataFrame, value: str = "inside") -> dict[str, float]:
    """Percent of the orders inside their normal range, for each part of the day, kind of stock, and time until the fill."""
    place, trades, kind = orders.place, orders.trades, orders.kind
    groups = {"all": place >= 0, "first_5_minutes": place < 5, "first_30_minutes": place < 30, "morning": (place >= 30) & (place < MIDDAY[0]),
              "midday": (place >= MIDDAY[0]) & (place < MIDDAY[1]), "afternoon": (place >= MIDDAY[1]) & (place < DAY - 30), "last_30_minutes": place >= DAY - 30,
              "busy_stocks": trades >= 20_000, "quiet_stocks": trades < 2_000, "filled_in_seconds": kind == "seconds", "filled_within_2_minutes": kind == "one minute",
              "filled_after_2_to_15_minutes": kind == "minutes", "several_fills": kind == "several fills", "few_prices_around": orders.local_bps.isna()}
    return {name: percent(100 * orders[value][mask].mean()) for name, mask in groups.items() if mask.any()}


def compare_spreads(quotes: pd.DataFrame, stocks_at: Callable[[pd.Timestamp, float], pd.DataFrame], x: Learned) -> pd.DataFrame:
    """Half of the calculated and of the real spread a few seconds after each invented order, one row per order and stock."""
    parts = []
    for (day, second), q in quotes[quotes.fill == 0].groupby(["day", "order_second"]):
        q = q.astype({"symbol": object}).set_index("symbol").join(stocks_at(day, second / 60)[["price", "days", "quote_bps"]], how="inner")
        factors = x.spread[class_of(SPREAD_CLASSES, q.quote_bps, q.price), q.place.to_numpy()]
        parts.append(pd.DataFrame({"symbol": q.index.to_numpy(dtype=object), "days": q.days.to_numpy(), "calculated": q.quote_bps.to_numpy() * factors, "real": q.half_bps.to_numpy()}))
    return pd.concat(parts, ignore_index=True)


def spread_accuracy(found: pd.DataFrame) -> dict[str, float]:
    """`calculated_to_real`: the middle of all orders. `typical_factor`: half of the calculated spreads are off by less than this factor."""
    off = np.log(found.calculated / found.real)
    return {"calculated_to_real": round(float(np.exp(off.median())), 2), "typical_factor": round(float(np.exp(off.abs().median())), 2),
            "orders": len(found), "symbols": int(found.symbol.nunique())}


def one_range(move_bps: float, quote_bps: float, x: Learned, p: dict, place: int, waited: float) -> float:
    """Half width of the normal range in bps of a market order at this time of day, `waited` minutes after its reference price, without the error of the cost."""
    variance = order_variance(variance_clock(x.move), np.array([place + 1 - waited]), np.array([[place + 1.0]]), np.ones((1, 1)))
    return float(half_width(p["range_90"], p["bounce"], np.array([move_bps]), variance, np.array([quote_bps * x.spread[-1, place]]))[0])


def against_midday(factors: np.ndarray) -> float:
    """How many times as large as at midday the usual value is in the first five minutes after the open."""
    return round(float(factors[:5].mean() / factors[slice(*MIDDAY)].mean()), 1)


def percent(value: float) -> float | None:
    return None if np.isnan(value) else round(float(value), 1)


def replay_new_stocks(clock: SessionClock, known: pd.DataFrame, model: OrderCostModel, x: Learned) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(`replay`, `compare_spreads`) for stocks and funds that were listed after the learning, on their first five trading days. On the first day the properties
    come from the minutes before the order, later from the daily prices before."""
    quotes, days = clean_quotes(read_quotes(clock, "new_quotes"))[0], {}

    def stocks_at(day: pd.Timestamp, minute: float) -> pd.DataFrame:
        if day not in days:
            bars = pd.read_parquet(PRICES / "new_minutes" / f"{day:%Y-%m-%d}.parquet").astype({"symbol": "str"})
            days[day] = {s: [b[c].to_numpy("float64") for c in ("minute", "high", "low", "close", "volume")] for s, b in bars.groupby("symbol")}
        before, rows = known.loc[day] if day in known.index.levels[0] else known.iloc[:0].droplevel(0), []
        for symbol, bars in days[day].items():
            done = int(np.searchsorted(bars[0], minute - 1, side="right"))                       # Minutes that ended before the order
            if symbol in before.index and done:
                rows.append((symbol, bars[3][done - 1], *before.loc[symbol, PROPERTIES[1:]]))
            elif symbol not in before.index and (found := first_day_properties(*bars, minute)):
                rows.append((symbol, bars[3][done - 1], *found, 0))
        table = pd.DataFrame(rows, columns=["symbol", *PROPERTIES]).set_index("symbol")
        return with_costs(table.astype({"days": int}), model)
    orders = replay(quotes, stocks_at, x, "new_minutes")
    market = read_market(clock, "new_minutes")
    market["measured"] = np.where(market["values"] >= MIN_VALUES, measured(market, x.move), np.nan)
    orders = orders.merge(market[["day", "symbol", "measured"]], on=["day", "symbol"], how="left")
    return orders.assign(first_day=orders.days == 0), compare_spreads(quotes, stocks_at, x)


# ---- the whole training
def as_file(x: Learned, fit: dict[str, float], start: date, end: date, tests: dict) -> dict:
    """The content of day_pattern.json, as the app reads it."""
    def classes(limits: list[dict], factors: np.ndarray) -> list[dict]:
        return [{**c, "factors": [round(float(v), 3) for v in f[list(MINUTES)]]} for c, f in zip(limits, factors)]
    return {"version": "day-pattern-2", "created": date.today().isoformat(), "period": f"{start:%B} to {end:%B %Y}", "period_start": start.isoformat(), "period_end": end.isoformat(),
            "source": "One-minute prices and quotes of all US exchanges (Alpaca, SIP feed)", "minutes": list(MINUTES), "move": classes([MOVE_CLASS], x.move[None]),
            "spread": classes(SPREAD_CLASSES, x.spread), **fit, "estimate": {"move_bps": dict(zip(("intercept", *SIZES), map(float, x.line)))}, "tests": tests}


def learn(clock: SessionClock) -> tuple[dict, dict[str, pd.DataFrame]]:
    """(day_pattern.json, the invented orders of all tests)."""
    split, cost = pd.Timestamp(TEST_FROM), json.loads((MODEL / "model.json").read_text(encoding="utf-8"))

    def app_model(y: Learned) -> OrderCostModel:
        """For the cost and its uncertainty at every time of the day. The numbers of the range are not known yet and not used."""
        return OrderCostModel(cost, as_file(y, {"local_weight": 0, "range_90": 1, "bounce": 1}, TEST_FROM, TEST_FROM, {}))
    model = app_model(Learned(np.ones(DAY), np.ones((len(SPREAD_CLASSES), DAY)), np.zeros(4)))
    chosen = pd.read_csv(PRICES / "chosen.csv", keep_default_na=False).set_index("symbol")
    known = properties(pd.read_parquet(PRICES / "daily_bars.parquet", columns=["symbol", "day", "high", "low", "close", "volume"]))
    minutes, market = read_moves(clock), read_market(clock).join(known, on=["day", "symbol"], how="inner")
    quotes, left_out = clean_quotes(read_quotes(clock))
    stocks = with_costs(quotes.groupby(["day", "symbol"], observed=True).middle.median().rename("price").to_frame().join(known, how="inner"), model)

    # Learned on the days before TEST_FROM
    old, new = minutes[minutes.day < split], minutes[minutes.day >= split]
    moves = old[old.move.notna()]
    average = by_step(moves, "move", MOVE_STEPS)[by_step(moves, "move", MOVE_STEPS, "size").min(axis=1) >= 20]       # The others trade too rarely just after the open
    trades = by_step(old, "trades", SPREAD_STEPS, "sum").fillna(0)
    usual = stocks[stocks.index.get_level_values("day") < split].groupby("symbol")[["quote_bps", "price"]].median()
    kind = pd.Series(class_of(SPREAD_CLASSES, usual.quote_bps, usual.price), index=usual.index)
    averages = Averages(average, by_step(quotes[quotes.day < split], "half_bps", SPREAD_STEPS), trades.div(trades.sum(axis=1), axis=0), kind, market[market.day < split])
    x = averages.learn()

    by_day = {day: s.droplevel("day").set_axis(s.index.get_level_values("symbol").astype(object)) for day, s in stocks.groupby(level="day")}

    def ordered(y: Learned) -> pd.DataFrame:
        found = replay(quotes, lambda day, minute: by_day[day], y)
        return found.assign(trades=found.symbol.map(chosen.trades))
    orders = ordered(x)
    fit = fit_range(orders[orders.day < split])
    orders = with_inside(orders, fit, app_model(x))

    # The same again without a fifth of the stocks, tested on exactly these in the months after: neither the stock nor the month is known
    late, names = market[market.day >= split], np.array(sorted({*market.symbol, *chosen.index}))
    late = late.assign(measured=measured(late, x.move))
    round_of, hidden_orders, hidden_moves = np.random.default_rng(3).permutation(len(names)) % HIDDEN_ROUNDS, [], []
    for k in range(HIDDEN_ROUNDS):
        hidden = set(names[round_of == k])
        y = averages.learn(hidden)
        o = ordered(y)
        is_hidden = o.symbol.isin(hidden)
        p, o = fit_range(o[(o.day < split) & ~is_hidden]), o[(o.day >= split) & is_hidden]
        hidden_orders.append(with_inside(o, p, app_model(y)))
        m = late[late.symbol.isin(hidden)]
        hidden_moves.append(m.assign(calculated=usual_moves(m, y.line)))
    hidden_orders, hidden_moves = pd.concat(hidden_orders), pd.concat(hidden_moves)

    # How well the movement is calculated for hidden stocks, compared with what the same stocks did in the months before
    early = averages.market.assign(measured=measured(averages.market, x.move))
    before = early[early["values"] >= MIN_VALUES].groupby("symbol").measured.median()
    sure = hidden_moves[hidden_moves["values"] >= MIN_VALUES]
    error, own = (sure.calculated / sure.measured - 1).abs(), sure.symbol.map(before) / sure.measured - 1
    quiet = hidden_moves[hidden_moves["values"].between(BANDS[0], MIN_VALUES - 1)]

    fresh, new_spreads = replay_new_stocks(clock, known, model, x)
    fresh = with_inside(fresh, fit, app_model(x))
    first, sure_fresh = fresh.first_day, fresh[fresh.measured.notna()].drop_duplicates(["day", "symbol"])
    kinds = pd.read_csv(PRICES / "listed.csv", keep_default_na=False).set_index("symbol").kind
    spreads = {"older": compare_spreads(quotes[quotes.day >= split], lambda day, minute: by_day[day], x), "new_first_day": new_spreads[new_spreads.days == 0],
               "new_second_to_fifth_day": new_spreads[new_spreads.days > 0]}
    errors = {"move": pattern_errors(new[new.symbol.isin(average.index)], "move", MOVE_STEPS, x.move[None, list(MOVE_STEPS)], pd.Series(0, index=average.index), lengths(MOVE_STEPS)),
              "spread": pattern_errors(quotes[quotes.day >= split], "half_bps", SPREAD_STEPS, x.spread[:, list(SPREAD_STEPS)], kind, averages.trades)}
    tests = {
        "learned_on": "August to October 2026", "tested_on": "November and December 2026", "cost_model": cost["version"],
        "stocks": int(minutes.symbol.nunique()), "days": int(minutes.day.nunique()), "minute_prices": len(minutes), "quotes": left_out["all"],
        "quotes_left_out": {k: v for k, v in left_out.items() if k != "all"}, "stocks_with_quotes": int(quotes.symbol.nunique()), "quote_days": int(quotes.day.nunique()),
        "move_factor_error_percent": percent(errors["move"]["factor"]), "move_error_smaller_percent": percent(errors["move"]["single"]),
        "spread_factor_error_percent": percent(errors["spread"]["factor"]), "spread_error_smaller_percent": percent(errors["spread"]["single"]),
        "invented_orders": {"learned": int((orders.day < split).sum()), "tested": int((orders.day >= split).sum())},
        "inside_range_percent": shares_inside(orders[orders.day >= split]), "inside_range_percent_learned": shares_inside(orders[orders.day < split]),
        "inside_range_percent_hidden_stocks": shares_inside(hidden_orders),
        "inside_range_percent_with_cost_error": shares_inside(orders[orders.day >= split], "inside_shown"),
        "inside_range_percent_hidden_stocks_with_cost_error": shares_inside(hidden_orders, "inside_shown"),
        "movement": {"symbols": int(market.symbol.nunique()), "days": int(market.day.nunique()), "minutes": int(market["values"].sum()),
                     "hidden_stocks_median_error": percent(100 * error.median()), "hidden_stocks_error_90": percent(100 * error.quantile(0.9)),
                     "hidden_quiet_stocks_median_error": percent(100 * (quiet.calculated / quiet.measured - 1).abs().median()),
                     "same_stock_months_before_median_error": percent(100 * own.abs().median()),
                     "one_number_for_all_median_error": percent(100 * (early[early["values"] >= MIN_VALUES].measured.median() / sure.measured - 1).abs().median())},
        "new_stocks": {"listed": "November and December 2026", "stocks": int(fresh.symbol.nunique()), "invented_orders": len(fresh),
                       **{f"inside_range_percent{name}": {"all": percent(100 * fresh[c].mean()), "first_day": percent(100 * fresh[c][first].mean()),
                                                          "second_to_fifth_day": percent(100 * fresh[c][~first].mean())}
                          for name, c in (("", "inside"), ("_with_cost_error", "inside_shown"))},
                       "movement_median_error": percent(100 * (sure_fresh.move_bps / sure_fresh.measured - 1).abs().median())},
        "spread_against_real_quotes": {f"{when}_{name}": spread_accuracy(found[found.symbol.map(kinds) == k]) for name, k in (("stocks", "stock"), ("funds", "ETF"))
                                       for when, found in spreads.items()},
        "first_5_minutes_against_midday": {"movement": against_midday(x.move), **{f"spread_{c['name'].replace(' ', '_')}": against_midday(f) for c, f in zip(SPREAD_CLASSES, x.spread)}},
        # A market order that is filled 5 seconds after it was sent. The reference price is half a minute old on average
        "busy_stock_range_bps": {"move_bps": 4.0, "quote_bps": 0.7, **{name: round(one_range(4.0, 0.7, x, fit, place, 35 / 60), 1) for name, place in (("just_after_open", 1), ("midday", 180))}}}
    return as_file(x, fit, minutes.day.min().date(), minutes.day.max().date(), tests), {"orders": orders, "hidden": hidden_orders, "new": fresh, "moves": hidden_moves}


def track(name: str, pattern: dict) -> str:
    from trade_performer.infrastructure.tracking import code_version, open_tracking
    tests = pattern["tests"]
    numbers = {k: v for k, v in tests.items() if isinstance(v, int | float)}
    for part, prefix in (("inside_range_percent", "inside_"), ("inside_range_percent_hidden_stocks", "inside_hidden_"), ("movement", "movement_"),
                         ("inside_range_percent_with_cost_error", "inside_shown_"), ("inside_range_percent_hidden_stocks_with_cost_error", "inside_shown_hidden_"),
                         ("first_5_minutes_against_midday", "open_against_midday_")):
        numbers |= {prefix + k: v for k, v in tests[part].items() if v is not None}
    for part, prefix in (("inside_range_percent", "inside_new_"), ("inside_range_percent_with_cost_error", "inside_shown_new_")):
        numbers |= {prefix + k: v for k, v in tests["new_stocks"][part].items() if v is not None}
    mlflow = open_tracking("order-cost-day-pattern")
    with mlflow.start_run(run_name=name, tags=code_version()) as run:
        mlflow.log_params({"version": pattern["version"], "cost_model": tests["cost_model"], "learned_on": tests["learned_on"], "tested_on": tests["tested_on"], "steps": len(MINUTES),
                           "max_gap_minutes": MAX_GAP, "window_minutes": WINDOW, "sessions": SESSIONS, "spread_classes": len(SPREAD_CLASSES), "hidden_rounds": HIDDEN_ROUNDS,
                           **{k: pattern[k] for k in ("local_weight", "range_90", "bounce")}, **{f"move_{k}": v for k, v in pattern["estimate"]["move_bps"].items()}})
        mlflow.log_metrics(numbers)
        mlflow.log_dict(pattern, "day_pattern.json")
    return run.info.run_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="write no file")
    parser.add_argument("--track", metavar="NAME", help="record the result in MLflow under this name")
    args = parser.parse_args(argv)
    if missing := [f for f in ("listed.csv", "daily_bars.parquet", "chosen.csv", "minutes", "quotes", "market_minutes", "new_minutes", "new_quotes") if not (PRICES / f).exists()]:
        print(f"Missing in {PRICES}: {', '.join(missing)}. Run scripts/collect_prices.py first.")
        return 2
    if not (MODEL / "model.json").exists():
        print("The cost model is missing. Run scripts/train_cost_model.py first, because the usual spread of a stock comes from it.")
        return 2
    pattern, _ = learn(SessionClock())
    print(json.dumps({k: v for k, v in pattern.items() if k not in ("move", "spread", "minutes")}, indent=1))
    names = [f"{kind}: {c['name']}" for kind in ("move", "spread") for c in pattern[kind]]
    print(pd.DataFrame([c["factors"] for kind in ("move", "spread") for c in pattern[kind]], index=names, columns=MINUTES).T.to_string())
    if not args.check:
        path = MODEL / "day_pattern.json"
        path.write_text(json.dumps(pattern, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"Written: {path}")
    if args.track:
        print(f"Recorded in MLflow as '{args.track}' (run {track(args.track, pattern)}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
