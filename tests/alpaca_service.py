"""A small imitation of Alpaca's price service. It keeps the rules that were seen in real requests on 29 December 2026."""
import threading
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from trade_performer.application.ports.market_data import BarRequest, Interval
from trade_performer.infrastructure.market_data.sources import alpaca_sources

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 8, 5, 18, 0, 30, tzinfo=UTC)               # A Wednesday, 14:00:30 in New York


class Alpaca:
    """Bars by symbol: (start, price, volume). `days` has the daily bars, if they are not in `bars`. `page` bars in one answer.
    `errors` are answered first, one for each request. `new_names` are symbols of today that did not exist on the day `asof`."""
    def __init__(self, bars=None, days=None, page=10_000, errors=(), new_names=()):
        self.bars, self.days, self.page, self.errors, self.new_names = bars or {}, days, page, list(errors), new_names
        self.seen, self.lock = [], threading.Lock()

    def __call__(self, request):
        q = dict(request.url.params)
        with self.lock:
            self.seen.append((q, request))
            if self.errors:
                error = self.errors.pop(0)
                if isinstance(error, Exception):
                    raise error
                return error
        first, last = datetime.fromisoformat(q["start"]), datetime.fromisoformat(q["end"])
        known = self.days if self.days is not None and q["timeframe"] == "1Day" else self.bars
        names = [s for s in sorted(q["symbols"].split(",")) if "asof" not in q or s not in self.new_names]
        rows = [(s, *bar) for s in names for bar in known.get(s, ()) if first <= bar[0] <= last]
        begin, found = int(q.get("page_token", 0)), defaultdict(list)
        end = begin + self.page
        for s, at, price, volume in rows[begin:end]:
            found[s].append({"t": f"{at.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}", **dict.fromkeys("ohlc", price), "v": volume, "n": 1, "vw": price})
        return httpx.Response(200, json={"bars": found, "next_page_token": str(end) if end < len(rows) else None})


def sources(service, now=NOW, **timing):
    """The daily and the one-minute source. `now` is a time or a function."""
    client = httpx.Client(transport=httpx.MockTransport(service), base_url="https://data.example")
    return alpaca_sources("public-id", "secret-key", client, now=now if callable(now) else lambda: now, **timing)


def day(y, m, d, tz=UTC):
    return datetime(y, m, d, tzinfo=tz)


def at(hour, minute=0, d=4):
    """A time in New York in August 2026. The 4th is the day before NOW."""
    return datetime(2026, 8, d, hour, minute, tzinfo=NY)


def minutes(day, symbol="AAPL"):
    """The request of the app for a trade date: from 20:00 the evening before."""
    end = datetime(day.year, day.month, day.day, 20, tzinfo=NY)
    return BarRequest(symbol, Interval.MINUTE, end - timedelta(days=1), end)


def daily(first, last, symbol="AAPL"):
    return BarRequest(symbol, Interval.DAILY, first, last)


def weekdays(first, last, price=10):
    """A daily bar for every weekday, stamped at midnight in New York."""
    days = (first + timedelta(days=i) for i in range((last - first).days + 1))
    return [(day(d.year, d.month, d.day, NY), price, 100) for d in days if d.weekday() < 5]
