"""Make the prices of the tests, tests/fixtures/samples/market. All of them are invented, so they may be in Git.

Usage: python scripts/make_test_prices.py            writes the files, always the same

Each stock takes a random path through the fills of the demo trades in tests/fixtures/samples, which are invented as well. The market at the time of an order
is a little better or worse than its fill. The files keep the gaps that the tests need: the one-minute prices and the older daily prices of MSFT have no volume,
and the first and the last five minutes of each session are missing.
"""
from __future__ import annotations

import csv
import gzip
import json
import math
import random
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from trade_performer.domain.services.sessions import SessionClock
from trade_performer.infrastructure.config.settings import ROOT

SAMPLES, NEW_YORK = ROOT / "tests" / "fixtures" / "samples", ZoneInfo("America/New_York")
ABOUT = {"dataset": "invented-for-tests", "coverage": "Invented prices for the tests, first and last 5 minutes of each session missing"}
HISTORY, FIRST, LAST = date(2024, 3, 1), date(2025, 1, 6), date(2025, 3, 7)     # Daily prices from HISTORY on, one-minute prices from FIRST on
SESSION, NIGHT, LEFT_OUT = 390, 60, 5                       # Minutes of a session, minutes that a night counts as, and those without a price at both ends
Row = tuple[str, ...]


@dataclass(frozen=True)
class Stock:
    start: float                                            # Price on the first day of the history
    move: float                                             # Usual change in a day
    volume: int                                             # Shares on every day
    crash: tuple[tuple[date, float], ...] = ()              # An older period: days, and the prices of these days


@dataclass(frozen=True)
class Fill:
    sent: datetime
    at: datetime
    side: str
    price: float


STOCKS = {
    "AAPL": Stock(200, 0.016, 50_000_000),
    "MSFT": Stock(400, 0.015, 20_000_000, ((date(2019, 10, 1), 100), (date(2020, 2, 18), 150), (date(2020, 3, 23), 100), (date(2020, 6, 30), 140))),
    "TSLA": Stock(300, 0.035, 80_000_000),
}


def read_fills() -> dict[str, list[Fill]]:
    """The demo trades, and the one that the tests enter by hand."""
    def new_york(text: str) -> datetime:
        at = datetime.fromisoformat(text)
        return at.astimezone(NEW_YORK) if at.tzinfo else at.replace(tzinfo=NEW_YORK)
    fills = defaultdict(list)
    with open(SAMPLES / "demo_executions.csv", encoding="utf-8", newline="") as f:
        for x in csv.DictReader(f):
            fills[x["symbol"]].append(Fill(new_york(x["order_time"]), new_york(x["executed_at"]), x["side"], float(x["price"])))
    for x in json.loads((SAMPLES / "demo_round_trips.json").read_text(encoding="utf-8"))["records"]:
        for end, side in (("entry", "BUY"), ("exit", "SELL")):
            fills[x["symbol"]].append(Fill(new_york(x[f"{end}_at"]), new_york(x[f"{end}_at"]), side, float(x[f"{end}_price"])))
    for side, at, price in (("BUY", "2025-03-07 10:00:05", 238.10), ("SELL", "2025-03-07 10:45:10", 238.30)):
        fills["AAPL"].append(Fill(new_york(at), new_york(at), side, price))
    return fills


def noise(rng: random.Random) -> float:
    """Between -1 and 1, mostly near 0. Made without functions whose last digit depends on the computer."""
    return rng.random() + rng.random() - 1


def walk(rng: random.Random, steps: Iterable[float], through: Mapping[int, float]) -> list[float]:
    """A random path with one price more than steps. At each position in `through` it has the price that stands there."""
    path = [1.0]
    for size in steps:
        path.append(path[-1] * (1 + size * noise(rng)))
    known = sorted(through)
    factor = {i: through[i] / path[i] for i in known}
    factor |= {0: factor[known[0]], len(path) - 1: factor[known[-1]]}
    places = sorted(factor)
    for a, b in zip(places, places[1:]):
        for i in range(a, b):
            path[i] *= factor[a] + (factor[b] - factor[a]) * (i - a) / (b - a)
    path[-1] *= factor[len(path) - 1]
    return path


def bar(rng: random.Random, name: str, first: float, last: float, room: float, fills: Sequence[float] = (), *more: str) -> Row:
    """Its range is a little wider than the move from the first to the last price, and holds the fills."""
    high, low = max(first, last, *fills) * (1 + room * rng.random()), min(first, last, *fills) * (1 - room * rng.random())
    return name, *(f"{x:.2f}" for x in (first, high, low, last)), *more


def days_of(rng: random.Random, days: Sequence[date], through: Mapping[date, float], move: float, volume: str) -> list[Row]:
    closes = walk(rng, [move * 2] * (len(days) - 1), {days.index(day): price for day, price in through.items()})
    opens = [closes[0], *(x * (1 + move / 2 * noise(rng)) for x in closes)]
    return [bar(rng, str(day), first, last, move / 2, (), volume) for day, first, last in zip(days, opens, closes)]


def prices(stock: Stock, fills: Sequence[Fill], clock: SessionClock, seed: str) -> tuple[list[Row], list[Row]]:
    """The daily and the one-minute prices."""
    rng, days = random.Random(seed), clock.sessions_between(FIRST, LAST)
    opened = {day: clock.hours(day)[0] for day in days}
    place = {day: i * (SESSION + 1) for i, day in enumerate(days)}          # Each day has one position more than minutes, because its last price stands there

    def position(at: datetime) -> int:
        return place[at.date()] + (at - opened[at.date()]) // timedelta(minutes=1)
    through, inside = {}, defaultdict(list)
    for x in fills:                                                         # The price before the minute of an order is the one that it finds
        inside[position(x.at)].append(x.price)
        worse = (2 + 10 * noise(rng)) / 10_000 * (1 if x.side == "BUY" else -1)
        if position(x.at) - position(x.sent) < 2:
            through.setdefault(position(x.sent), x.price / (1 + worse))
    for i, found in inside.items():
        through.setdefault(i + 1, found[-1])
    minute = stock.move * 2.4 / math.sqrt(SESSION + NIGHT)
    steps = ([minute] * SESSION + [minute * math.sqrt(NIGHT)]) * len(days)
    path = walk(rng, steps[:-1], through)

    minutes, daily = [], []
    for day in days:
        whole = [bar(rng, f"{opened[day] + timedelta(minutes=m):%Y-%m-%dT%H:%M:%SZ}", path[i], path[i + 1], minute / 4, inside.get(i, ())) for m, i in
                 enumerate(range(place[day], place[day] + SESSION))]
        minutes += whole[LEFT_OUT:-LEFT_OUT]
        highest, lowest = max((x[2] for x in whole), key=float), min((x[3] for x in whole), key=float)
        daily.append((str(day), whole[0][1], highest, lowest, whole[-1][4], str(stock.volume)))
    before = [*clock.sessions_between(HISTORY, FIRST - timedelta(days=1)), FIRST]
    older = days_of(rng, before, {before[0]: stock.start, FIRST: path[0]}, stock.move, str(stock.volume))[:-1]
    crash = days_of(rng, clock.sessions_between(stock.crash[0][0], stock.crash[-1][0]), dict(stock.crash), stock.move, "") if stock.crash else []
    return crash + older + daily, minutes


def make(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    clock, fills, head = SessionClock(), read_fills(), ("open", "high", "low", "close")
    for symbol, stock in STOCKS.items():
        daily, minutes = prices(stock, fills[symbol], clock, symbol)
        with open(folder / f"{symbol}_1d.csv", "w", encoding="utf-8", newline="") as f:
            csv.writer(f, lineterminator="\n").writerows([("day", *head, "volume"), *daily])
        lines = "\n".join(map(",".join, [("start_utc", *head), *minutes])) + "\n"
        (folder / f"{symbol}_1m.csv.gz").write_bytes(gzip.compress(lines.encode(), mtime=0))
    (folder / "about.json").write_text(json.dumps(ABOUT, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    make(SAMPLES / "market")
