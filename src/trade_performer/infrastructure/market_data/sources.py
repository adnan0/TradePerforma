"""Market-data sources: Alpaca, Databento, Twelve Data, and an offline sample for demonstrations. Alpaca IEX gives only the latest price."""
from __future__ import annotations

import csv
import gzip
import io
import json
import logging
import math
import re
import threading
import time
import zipfile
from bisect import bisect_left
from collections import defaultdict, deque
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta, tzinfo
from decimal import Decimal
from functools import cached_property, lru_cache
from operator import attrgetter
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from trade_performer.application.errors import DataUnavailable
from trade_performer.application.ports.market_data import BarRequest, Interval, LatestPrice, MarketDataResult
from trade_performer.domain.models import Bar
from trade_performer.domain.services.sessions import POST_CLOSE

log = logging.getLogger(__name__)
NEW_YORK = ZoneInfo("America/New_York")
PACK = "prices.zip"                         # All offline prices in one file. scripts/prepare_sample_market_data.py makes it


class ProviderDown(DataUnavailable):
    """The problem is the connection or the account, not this request. The next request would fail too, so the router waits before it tries again."""


def midnight(day: date, tz: tzinfo = UTC) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=tz)


def with_retries[T](call: Callable[[], T], is_temporary: Callable[[Exception], bool], waits: tuple[float, ...] = (1, 3)) -> T:
    """At most three attempts, with increasing delay, and only for temporary problems."""
    for wait in (*waits, None):
        try:
            return call()
        except Exception as exc:
            if wait is None or not is_temporary(exc):
                raise
            time.sleep(wait)
    raise AssertionError("unreachable")


class DatabentoSource:
    provider = "Databento"

    def __init__(self, api_key: str, dataset: str, interval: Interval, published_start: date, coverage: str, max_cost_usd: float = 1.0):
        self.dataset, self.interval, self.coverage = dataset, interval, coverage
        self.schema = f"ohlcv-{interval}"
        self._published_start, self._key, self._max_cost = published_start, api_key, max_cost_usd

    @cached_property
    def _client(self):
        import databento
        return databento.Historical(self._key)

    @cached_property
    def available(self) -> tuple[datetime, datetime]:
        """The range the provider reports for this account."""
        r = self._client.metadata.get_dataset_range(self.dataset)
        r = r.get("schema", {}).get(self.schema, r)
        # The provider reports nanoseconds; Python keeps microseconds.
        start, end = (datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", r[k])) for k in ("start", "end"))
        return start, end

    def unsuitable(self, request: BarRequest) -> str | None:
        if request.interval is not self.interval:
            return f"{self.dataset} is used only for {self.interval} bars"
        if request.start < midnight(self._published_start):
            return f"{self.dataset} starts on {self._published_start}"
        return None

    def fetch(self, request: BarRequest) -> MarketDataResult:
        import databento as db

        try:
            start, end = self.available
            if request.start >= end or request.start < start:
                raise DataUnavailable(f"{self.dataset} covers {start:%Y-%m-%d} to {end:%Y-%m-%d} for this account")
            query = dict(dataset=self.dataset, schema=self.schema, symbols=request.symbol, start=request.start, end=min(request.end, end))
            if request.interval is Interval.MINUTE and request.end - request.start > timedelta(days=366):
                cost = self._client.metadata.get_cost(**query)
                if cost > self._max_cost:
                    raise DataUnavailable(f"The request would cost about ${cost:.2f}, above the ${self._max_cost:.2f} limit")
            store = with_retries(lambda: self._client.timeseries.get_range(**query),
                                 lambda e: isinstance(e, db.BentoServerError) or getattr(e, "http_status", 0) == 429)
        except db.BentoClientError as exc:
            code = {401: "NOT_ENTITLED", 403: "NOT_ENTITLED", 422: "UNKNOWN_SYMBOL", 429: "RATE_LIMITED"}.get(exc.http_status)
            raise DataUnavailable(f"{self.dataset} refused the request (HTTP {exc.http_status})", code=code) from exc
        except (db.BentoError, OSError) as exc:             # Without internet the library lets the error of the connection through
            raise ProviderDown(f"{self.dataset} could not be reached") from exc
        frame = store.to_df(price_type="decimal")
        # Only the daily prices have the volume of the whole market. The one-minute sets have a small part of it (EQUS.MINI: about 4%), so it is left out
        whole = self.interval is Interval.DAILY
        bars = [Bar(ts.to_pydatetime(), o, h, lo, c, Decimal(int(v)) if whole else None) for ts, o, h, lo, c, v in
                zip(frame.index, frame["open"], frame["high"], frame["low"], frame["close"], frame["volume"])]
        return MarketDataResult(request.symbol, request.interval, self.provider, self.dataset, self.schema, "none", self.coverage, True,
                                request.start, request.end, bars, datetime.now(UTC))


def databento_sources(api_key: str) -> list[DatabentoSource]:
    """In routing order. The dates are the documented starts; the account's own range is checked before each request."""
    return [
        DatabentoSource(api_key, "EQUS.SUMMARY", Interval.DAILY, date(2018, 5, 1), "Consolidated US equities"),
        DatabentoSource(api_key, "EQUS.MINI", Interval.MINUTE, date(2023, 3, 28), "Databento US Equities Mini"),
        DatabentoSource(api_key, "XNAS.ITCH", Interval.MINUTE, date(2018, 5, 1), "Nasdaq venue only"),
    ]


class TwelveDataSource:
    """Daily fallback. Display terms are not confirmed, so results are for internal calculation only."""
    provider, dataset, schema = "Twelve Data", "time_series", "1day"
    PER_MINUTE, PER_DAY = 8, 800

    def __init__(self, api_key: str, client: httpx.Client | None = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self._client = client or httpx.Client(base_url="https://api.twelvedata.com", timeout=20)
        self._headers = {"Authorization": f"apikey {api_key}"}
        self._calls: deque[float] = deque()
        self._lock, self._clock, self._sleep = threading.Lock(), clock, sleep

    def unsuitable(self, request: BarRequest) -> str | None:
        return None if request.interval is Interval.DAILY else "Twelve Data is not used for intraday reference prices"

    def _take_credit(self) -> None:
        with self._lock:
            now = self._clock()
            while self._calls and now - self._calls[0] > 86_400:
                self._calls.popleft()
            if len(self._calls) >= self.PER_DAY:
                raise DataUnavailable("The Twelve Data daily limit is used up", code="RATE_LIMITED")
            if len(self._calls) >= self.PER_MINUTE:
                wait = 60 - (now - self._calls[-self.PER_MINUTE])
                if wait > 0:
                    self._sleep(wait)
            self._calls.append(self._clock())

    def fetch(self, request: BarRequest) -> MarketDataResult:
        def call() -> dict:
            self._take_credit()
            r = self._client.get("/time_series", headers=self._headers, params={
                "symbol": request.symbol, "interval": "1day", "adjust": "splits", "order": "ASC", "outputsize": 5000,
                "start_date": request.start.date().isoformat(), "end_date": request.end.date().isoformat()})
            r.raise_for_status()
            return r.json()

        def temporary(e: Exception) -> bool:
            return isinstance(e, httpx.TransportError) or (isinstance(e, httpx.HTTPStatusError) and e.response.status_code >= 500)

        try:
            data = with_retries(call, temporary)
        except httpx.HTTPError as exc:
            raise ProviderDown("Twelve Data could not be reached") from exc
        if data.get("status") == "error":
            code = {401: "NOT_ENTITLED", 403: "NOT_ENTITLED", 404: "UNKNOWN_SYMBOL", 429: "RATE_LIMITED"}.get(data.get("code"))
            raise DataUnavailable(f"Twelve Data refused the request (code {data.get('code')})", code=code)
        bars = [Bar(midnight(date.fromisoformat(v["datetime"][:10])), *(Decimal(v[k]) for k in ("open", "high", "low", "close")),
                    Decimal(v["volume"]) if v.get("volume") else None) for v in data.get("values", [])]
        bars = [b for b in bars if request.start <= b.start < request.end]
        return MarketDataResult(request.symbol, request.interval, self.provider, self.dataset, self.schema, "splits",
                                "Twelve Data daily, split-adjusted", False, request.start, request.end, bars, datetime.now(UTC))


class AlpacaApi:
    """The connection that both Alpaca sources share, because the limit of requests counts for the whole account."""
    PER_MINUTE = 180                        # The free plan allows 200
    PAGE = 10_000                           # The most bars in one answer, counted over all symbols

    def __init__(self, api_key: str, secret_key: str, client: httpx.Client | None = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, now: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self._client = client or httpx.Client(base_url="https://data.alpaca.markets", timeout=httpx.Timeout(20, connect=5))
        self._headers = {"APCA-API-KEY-ID": api_key, "APCA-API-SECRET-KEY": secret_key}
        self._calls: deque[float] = deque(maxlen=self.PER_MINUTE)
        self._free_at = -math.inf
        self._lock, self.clock, self._sleep, self.now = threading.Lock(), clock, sleep, now

    def _take_turn(self) -> None:
        with self._lock:
            now = self.clock()
            wait = max(self._free_at, self._calls[0] + 60 if len(self._calls) == self.PER_MINUTE else now) - now
            if wait > 0:
                self._sleep(wait)
            self._calls.append(self.clock())

    def _pause(self, headers: Mapping[str, str]) -> None:
        """Too many requests, for example because another program uses the same account. All threads wait as long as Alpaca says, at most a minute."""
        try:
            seconds = float(headers["Retry-After"]) if "Retry-After" in headers else float(headers["X-RateLimit-Reset"]) - self.now().timestamp()
        except (KeyError, ValueError):
            seconds = 10
        with self._lock:
            self._free_at = self.clock() + min(max(seconds, 1), 60)

    def _get(self, params: dict) -> dict:
        def call() -> dict:
            self._take_turn()
            r = self._client.get("/v2/stocks/bars", headers=self._headers, params=params)
            if r.status_code == 429:
                self._pause(r.headers)
            r.raise_for_status()
            return json.loads(r.content, parse_float=Decimal, parse_int=Decimal)        # Prices stay exactly as they were sent

        def temporary(e: Exception) -> bool:
            status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else 0
            return isinstance(e, httpx.TransportError) or status == 429 or status >= 500

        try:
            return with_retries(call, temporary)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status >= 500:
                raise ProviderDown("Alpaca could not be reached") from exc
            code = {400: "UNKNOWN_SYMBOL", 401: "NOT_ENTITLED", 403: "NOT_ENTITLED", 422: "UNKNOWN_SYMBOL", 429: "RATE_LIMITED"}.get(status)
            raise (ProviderDown if status in (401, 429) else DataUnavailable)(f"Alpaca refused the request (HTTP {status})", code=code) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderDown("Alpaca could not be reached") from exc

    def bars(self, symbols: Collection[str], first: datetime, last: datetime, asof: date | str | None, **query) -> dict[str, list[dict]]:
        """All pages of one question, by symbol. A bar that starts exactly at `last` is included."""
        params = {"symbols": ",".join(symbols), "start": first.isoformat(), "end": last.isoformat(), "feed": "sip", "limit": self.PAGE, **query}
        if asof:
            params["asof"] = str(asof)
        found: dict[str, list[dict]] = defaultdict(list)
        while True:
            page = self._get(params)
            for symbol, rows in (page.get("bars") or {}).items():
                found[symbol] += rows
            if not page.get("next_page_token"):
                return found
            params["page_token"] = page["next_page_token"]


class AlpacaSource:
    """Prices of every listed US symbol, from the whole market, free with the user's own Alpaca account.

    Terms, read on 29 December 2026: the free plan may be used "solely for your own personal and non-commercial purposes" (section "Personal and
    Non-Commercial Usage", files.alpaca.markets/disclosures/library/TermsAndConditions.pdf). So the owner of the account may see the prices in this
    app on their own computer, and `display_allowed` is True. Other people may not see them without Alpaca's consent: use the offline sample there.
    """
    provider, dataset, coverage, display_allowed = "Alpaca", "SIP", "All US exchanges, consolidated (SIP)", True
    FIRST_DAY = date(2016, 1, 1)
    DELAY = timedelta(minutes=16)           # The free plan does not deliver the last 15 minutes
    CALENDAR = "SPY"                        # Has a price on every trading day
    REMEMBER = 900                          # Seconds in which a question that had no prices is not asked again
    NOT_OVER = "the last day was not over when the prices were loaded"

    def __init__(self, api: AlpacaApi, interval: Interval):
        self._api, self.interval, self._daily = api, interval, interval is Interval.DAILY
        self.schema, self._adjustment, self.adjustment_mode = ("1Day", "split", "splits") if self._daily else ("1Min", "raw", "none")
        self._empty: dict[BarRequest, float] = {}

    def unsuitable(self, request: BarRequest) -> str | None:
        if request.interval is not self.interval:
            return f"Used only for {'daily' if self._daily else 'one-minute'} prices"
        if request.start < midnight(self.FIRST_DAY):
            return f"Prices start in {self.FIRST_DAY.year}"
        if not re.fullmatch(r"[A-Z0-9]+(\.[A-Z0-9]+)*", request.symbol):        # Alpaca would refuse the request, also for all other symbols in it
            return f"{request.symbol} is not written like a US stock symbol"
        return None

    def complete_until(self) -> datetime:
        """Nothing is missing before this moment. A day ends at 20:00 in New York."""
        at = self._api.now() - self.DELAY
        if not self._daily:
            return at.replace(second=0, microsecond=0)
        local = at.astimezone(NEW_YORK)
        return midnight(local.date() + timedelta(days=local.time() >= POST_CLOSE))

    def _is_empty(self, request: BarRequest) -> bool:
        return self._api.clock() - self._empty.get(request, -math.inf) < self.REMEMBER

    def _result(self, request: BarRequest, bars: list[Bar], until: datetime) -> MarketDataResult:
        return MarketDataResult(request.symbol, request.interval, self.provider, self.dataset, self.schema, self.adjustment_mode, self.coverage,
                                self.display_allowed, request.start, min(request.end, until), bars, self._api.now(),
                                (self.NOT_OVER,) if until < request.end else ())

    def fetch(self, request: BarRequest) -> MarketDataResult:
        return self._result(request, [], request.end) if self._is_empty(request) else self._load([request])[0]

    def batches(self, requests: Sequence[BarRequest]) -> list[list[BarRequest]]:
        """One-minute prices: symbols of the same day. Daily prices: symbols of a similar period. A group has about one page, because a page takes two
        seconds and several groups at the same time are faster than one long row of pages."""
        groups: list[list[BarRequest]] = []
        a_day = 5 / 7 if self._daily else 650           # Bars per symbol. With early and late hours, a busy stock has trades in about 650 minutes
        for r in sorted((r for r in requests if not self._is_empty(r)), key=lambda r: (r.start, r.end, r.symbol)):
            group = groups[-1] if groups else []
            days = (max(x.end for x in [*group, r]) - (group or [r])[0].start) / timedelta(days=1)
            if group and (len(group) + 1) * days * a_day <= self._api.PAGE and (self._daily or r.start == group[0].start):
                group.append(r)
            else:
                groups.append([r])
        return groups

    def fetch_many(self, batch: Sequence[BarRequest]) -> list[MarketDataResult]:
        return [x for x in self._load(batch) if x.bars]

    def _load(self, requests: Sequence[BarRequest]) -> list[MarketDataResult]:
        """One question for the whole group, over the widest of its periods."""
        until = self.complete_until()
        start, end = min(r.start for r in requests), min(max(r.end for r in requests), until)
        if start >= end:
            raise DataUnavailable("The free plan has a daily price only after the end of the day, 20:00 in New York" if self._daily else
                                  "The free plan has prices only up to 15 minutes ago, so there are none for this time yet")
        same_end, out = len({r.end for r in requests}) == 1, []
        rows = self._rows(sorted({r.symbol for r in requests}), start, end, same_end)
        for r in requests:
            mine = {at: x for at, x in rows.get(r.symbol, {}).items() if r.start <= at < r.end}
            if not same_end and any(r.start <= day < r.end and day not in mine for day in rows[self.CALENDAR]):
                continue                    # Days are missing, so this is a new or a renamed stock. `fetch` finds out which
            # On a day without a trade Alpaca repeats the last price with the volume 0
            bars = [Bar(at, x["o"], x["h"], x["l"], x["c"], x["v"]) for at, x in sorted(mine.items()) if x["v"]]
            if not bars and r.end <= until:
                self._empty[r] = self._api.clock()
            out.append(self._result(r, bars, until))
        return out

    def _rows(self, symbols: list[str], start: datetime, end: datetime, same_end: bool) -> dict[str, dict[datetime, dict]]:
        """Alpaca's bars by symbol and start. A stock that was renamed is found under the symbol that it had on the day `asof`."""
        if self._daily:                     # As exact moments: a date alone means the whole day, which is refused for today
            day = (end - timedelta(days=1)).astimezone(UTC).date()
            span = midnight(start.astimezone(UTC).date(), NEW_YORK), midnight(day, NEW_YORK)
        else:
            span = start, end - timedelta(minutes=1)
            day = span[1].astimezone(NEW_YORK).date()

        def ask(names: Collection[str], asof: date | str | None) -> dict[str, list[dict]]:
            return self._api.bars(names, *span, asof, timeframe=self.schema, adjustment=self._adjustment)
        if same_end:
            found = ask(symbols, day)
            if missing := [s for s in symbols if s not in found]:       # Some brokers write old trades with the symbol of today
                found |= ask(missing, None)
        else:                               # No single day fits all of them. "-" gives the bars that had this symbol on their own day
            found = ask(sorted({*symbols, self.CALENDAR}), "-")
        return {s: {self._start(x["t"]): x for x in bars} for s, bars in found.items()}

    def _start(self, text: str) -> datetime:
        """Daily bars are stamped at midnight in New York, and at 00:00 UTC of the same date in the app."""
        at = datetime.fromisoformat(text)
        return midnight(at.astimezone(NEW_YORK).date()) if self._daily else at


def alpaca_sources(api_key: str, secret_key: str, client: httpx.Client | None = None, **timing) -> list[AlpacaSource]:
    """Daily prices adjusted for splits, and one-minute prices as they were traded, early and late hours included."""
    api = AlpacaApi(api_key, secret_key, client, **timing)
    return [AlpacaSource(api, Interval.DAILY), AlpacaSource(api, Interval.MINUTE)]


class AlpacaLatest:
    provider = "Alpaca"

    def __init__(self, api_key: str, secret_key: str):
        self._keys = api_key, secret_key

    def latest(self, symbol: str) -> LatestPrice:
        from alpaca.common.exceptions import APIError
        from alpaca.data.enums import DataFeed
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.data.requests import StockLatestTradeRequest

        try:
            trades = StockHistoricalDataClient(*self._keys).get_stock_latest_trade(
                StockLatestTradeRequest(symbol_or_symbols=symbol, feed=DataFeed.IEX))
            trade = trades[symbol]
        except (APIError, KeyError, OSError) as exc:
            raise DataUnavailable(f"Alpaca IEX has no latest price for {symbol}") from exc
        return LatestPrice(symbol, Decimal(str(trade.price)), trade.timestamp, self.provider, "IEX only, not consolidated")


@lru_cache(maxsize=8)                       # An analysis takes the symbols one after the other, and a file can need 10 MB of memory
def _read_sample(folder: Path | zipfile.Path, name: str) -> list[Bar]:
    data = (folder / name).read_bytes()
    lines = (gzip.decompress(data) if name.endswith(".gz") else data).decode("utf-8").splitlines()
    bars = [Bar(datetime.fromisoformat(r[0]) if "T" in r[0] else midnight(date.fromisoformat(r[0])), *map(Decimal, r[1:5]),
                Decimal(r[5]) if len(r) > 5 and r[5] else None) for r in csv.reader(lines[1:])]
    return sorted(bars, key=attrgetter("start"))


class SampleFileSource:
    """Offline sample for demonstrations and tests. Used only when MARKET_SAMPLE_DIR is set, and always last. The folder holds the prices in one file, PACK,
    or in a file for each symbol. `about.json` says where they come from. Without it they are those of the first sample."""
    provider, dataset = "Offline sample", "kaggle-yug201"
    coverage = "Public Kaggle sample, unofficial prices, first and last 5 minutes of each session missing"
    daily_adjustment = "none"

    def __init__(self, folder: Path):
        self._folder: Path | zipfile.Path = folder
        if (pack := folder / PACK).is_file():
            try:                            # Read as a whole, so that a new file can take its place while the app is running
                self._folder = zipfile.Path(zipfile.ZipFile(io.BytesIO(pack.read_bytes())))
            except (OSError, zipfile.BadZipFile) as exc:
                log.warning("%s cannot be read: %s", pack, exc)
        about = self._folder / "about.json"
        if about.exists():
            text = json.loads(about.read_text(encoding="utf-8"))
            self.dataset, self.coverage = text.get("dataset", folder.name), text.get("coverage", "Prices from files on this computer")
            self.daily_adjustment = text.get("daily_adjustment", "none")

    @property
    def has_prices(self) -> bool:
        """Git ignores PACK, so a new copy of the project has no prices."""
        return any(self._folder.glob("*.csv*"))

    def _file(self, symbol: str, interval: Interval) -> str | None:
        return next((name for name in (f"{symbol}_{interval}.csv", f"{symbol}_{interval}.csv.gz") if (self._folder / name).exists()), None)

    def stored(self, symbol: str, interval: Interval) -> list[Bar]:
        """All prices of a symbol, sorted by time."""
        name = self._file(symbol, interval)
        return _read_sample(self._folder, name) if name else []

    def unsuitable(self, request: BarRequest) -> str | None:
        return None if self._file(request.symbol, request.interval) else f"The stored prices do not include {request.symbol}"

    def fetch(self, request: BarRequest) -> MarketDataResult:
        whole = self.stored(request.symbol, request.interval)
        first, last = (bisect_left(whole, x.astimezone(UTC), key=attrgetter("start")) for x in (request.start, request.end))
        bars, adjustment = whole[first:last], self.daily_adjustment if request.interval is Interval.DAILY else "none"
        return MarketDataResult(request.symbol, request.interval, self.provider, self.dataset, str(request.interval), adjustment, self.coverage, True,
                                request.start, request.end, bars, datetime.now(UTC), ("NO_VOLUME",) if any(b.volume is None for b in bars) else ())

    def batches(self, requests: Sequence[BarRequest]) -> list[list[BarRequest]]:
        """Everything from one file together."""
        files: dict[tuple[str, Interval], list[BarRequest]] = defaultdict(list)
        for r in requests:
            files[r.symbol, r.interval].append(r)
        return list(files.values())

    def fetch_many(self, batch: Sequence[BarRequest]) -> list[MarketDataResult]:
        return [x for x in map(self.fetch, batch) if x.bars]
