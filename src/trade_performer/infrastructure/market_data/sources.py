"""Market-data sources: Databento, Twelve Data, Alpaca IEX, and an offline sample for demonstrations."""
from __future__ import annotations

import csv
import gzip
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import cached_property, lru_cache
from pathlib import Path

import httpx

from trade_performer.application.errors import DataUnavailable
from trade_performer.application.ports.market_data import BarRequest, Interval, LatestPrice, MarketDataResult
from trade_performer.domain.models import Bar


def midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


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

        start, end = self.available
        if request.start >= end or request.start < start:
            raise DataUnavailable(f"{self.dataset} covers {start:%Y-%m-%d} to {end:%Y-%m-%d} for this account")
        query = dict(dataset=self.dataset, schema=self.schema, symbols=request.symbol, start=request.start, end=min(request.end, end))
        try:
            if request.interval is Interval.MINUTE and request.end - request.start > timedelta(days=366):
                cost = self._client.metadata.get_cost(**query)
                if cost > self._max_cost:
                    raise DataUnavailable(f"The request would cost about ${cost:.2f}, above the ${self._max_cost:.2f} limit")
            store = with_retries(lambda: self._client.timeseries.get_range(**query),
                                 lambda e: isinstance(e, db.BentoServerError) or getattr(e, "http_status", 0) == 429)
        except db.BentoClientError as exc:
            code = {401: "NOT_ENTITLED", 403: "NOT_ENTITLED", 422: "UNKNOWN_SYMBOL", 429: "RATE_LIMITED"}.get(exc.http_status)
            raise DataUnavailable(f"{self.dataset} refused the request (HTTP {exc.http_status})", code=code) from exc
        except db.BentoError as exc:
            raise DataUnavailable(f"{self.dataset} could not be reached") from exc
        frame = store.to_df(price_type="decimal")
        bars = [Bar(ts.to_pydatetime(), o, h, lo, c, Decimal(int(v))) for ts, o, h, lo, c, v in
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
            raise DataUnavailable("Twelve Data could not be reached") from exc
        if data.get("status") == "error":
            code = {401: "NOT_ENTITLED", 403: "NOT_ENTITLED", 404: "UNKNOWN_SYMBOL", 429: "RATE_LIMITED"}.get(data.get("code"))
            raise DataUnavailable(f"Twelve Data refused the request (code {data.get('code')})", code=code)
        bars = [Bar(midnight(date.fromisoformat(v["datetime"][:10])), *(Decimal(v[k]) for k in ("open", "high", "low", "close")),
                    Decimal(v["volume"]) if v.get("volume") else None) for v in data.get("values", [])]
        bars = [b for b in bars if request.start <= b.start < request.end]
        return MarketDataResult(request.symbol, request.interval, self.provider, self.dataset, self.schema, "splits",
                                "Twelve Data daily, split-adjusted", False, request.start, request.end, bars, datetime.now(UTC))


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


@lru_cache(maxsize=64)
def _read_sample(path: Path) -> list[Bar]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        next(reader)
        return [Bar(datetime.fromisoformat(r[0]) if "T" in r[0] else midnight(date.fromisoformat(r[0])), *map(Decimal, r[1:5])) for r in reader]


class SampleFileSource:
    """Offline public sample for demonstrations and tests. Used only when MARKET_SAMPLE_DIR is set, and always last."""
    provider, dataset = "Offline sample", "kaggle-yug201"

    def __init__(self, folder: Path):
        self._folder = folder

    def _path(self, request: BarRequest) -> Path:
        return self._folder / f"{request.symbol}_{request.interval}{'.csv' if request.interval is Interval.DAILY else '.csv.gz'}"

    def unsuitable(self, request: BarRequest) -> str | None:
        return None if self._path(request).exists() else f"The offline sample has no {request.symbol} {request.interval} bars"

    def fetch(self, request: BarRequest) -> MarketDataResult:
        bars = [b for b in _read_sample(self._path(request)) if request.start <= b.start < request.end]
        return MarketDataResult(request.symbol, request.interval, self.provider, self.dataset, str(request.interval), "none",
                                "Public Kaggle sample, unofficial prices, first and last 5 minutes of each session missing", True,
                                request.start, request.end, bars, datetime.now(UTC), ("NO_VOLUME",))
