"""Choose a source for each request, use the cache first, and never hide which source was used."""
from __future__ import annotations

import logging
import math
import time
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta
from threading import Lock

from trade_performer.application.errors import DataUnavailable
from trade_performer.application.ports.market_data import (
    BarCache,
    BarRequest,
    Interval,
    LatestPrice,
    ManySymbolsSource,
    MarketDataResult,
    MarketDataSource,
    Span,
)
from trade_performer.domain.services.sessions import POST_CLOSE, SessionClock

from .sources import ProviderDown, midnight

log = logging.getLogger(__name__)
AT_ONCE = 4                                 # Requests at the same time when many symbols are loaded
PAUSE = 20                                  # Seconds without a new attempt after a provider could not be reached


class MarketDataRouter:
    def __init__(self, sources: Sequence[MarketDataSource], clock: SessionClock, cache: BarCache | None = None, latest=None,
                 symbols: Mapping[tuple[str, str], str] | None = None):
        self.sources, self.clock, self.cache, self._latest = list(sources), clock, cache, latest
        self._symbols = symbols or {}
        self._loading = Lock()
        self._down: dict[int, tuple[float, str, str]] = {}  # Sources that could not be reached: when, message, and code

    def _provider_symbol(self, provider: str, symbol: str) -> str:
        return self._symbols.get((provider, symbol), symbol)

    def _own(self, source: MarketDataSource, request: BarRequest) -> BarRequest:
        """The request in the notation of the provider."""
        return replace(request, symbol=self._provider_symbol(source.provider, request.symbol))

    def _check_pause(self, source: MarketDataSource) -> None:
        """A provider that could not be reached a moment ago fails at once. Otherwise a run without internet would wait at every symbol."""
        since, message, code = self._down.get(id(source), (-math.inf, "", ""))
        if time.monotonic() - since < PAUSE:
            raise DataUnavailable(message, code=code)

    def _note(self, source: MarketDataSource, problem: Exception) -> None:
        if isinstance(problem, ProviderDown):
            self._down[id(source)] = time.monotonic(), problem.message, problem.code

    @staticmethod
    def _enough(source: MarketDataSource, request: BarRequest, only: Span | None = None) -> BarRequest:
        """What a stored result must cover. Of a day that is not over, this is the part that is needed, as far as the provider has it by now."""
        end = min(request.end, only[1]) if only else request.end
        if hasattr(source, "complete_until"):
            end = min(end, source.complete_until())
        return replace(request, end=end) if end > request.start else request

    def bars(self, request: BarRequest, only: Span | None = None) -> MarketDataResult:
        """One source serves the whole range, so prices from different sources are never mixed.

        `only` is the part the caller needs. The whole range is still fetched and stored, and stored bars outside `only` are not loaded.
        """
        problems: dict[str, str] = {}
        code = None
        for source in self.sources:
            name, own = f"{source.provider} {source.dataset}", self._own(source, request)
            if reason := source.unsuitable(own):
                problems.setdefault(name, reason)       # Two sources can have the same name, for daily and for one-minute prices
                continue
            try:
                cached = self.cache.find(source, self._enough(source, request, only), only) if self.cache else None
                if cached is None:
                    self._check_pause(source)
                result = cached or replace(source.fetch(own), symbol=request.symbol)
                if result.bars or (cached and only):
                    if self.cache and not cached:
                        self.cache.save([result])
                    return result
                problems[name] = "No bars were returned for this range"
            except DataUnavailable as exc:
                problems[name], code = exc.message, exc.code
                self._note(source, exc)
        reasons = [f"{name}: {reason}" for name, reason in problems.items()] or ["No market-data source is configured"]
        log.info("No market data for %s %s: %s", request.symbol, request.interval, "; ".join(reasons))
        raise DataUnavailable(f"No suitable market data for {request.symbol} ({request.interval} bars)", reasons,
                              code if len(problems) == 1 else None)

    # ---- the requests of the analysis
    def _history(self, symbol: str, first: date, last: date, lookback: int) -> BarRequest:
        return BarRequest(symbol, Interval.DAILY, midnight(self.clock.session_offset(first, -lookback)), midnight(last))

    def _day(self, symbol: str, day: date) -> BarRequest:
        start, end = (datetime.combine(d, POST_CLOSE, self.clock.tz) for d in (day - timedelta(days=1), day))
        return BarRequest(symbol, Interval.MINUTE, start, end)

    def daily_history(self, symbol: str, first: date, last: date, lookback: int) -> MarketDataResult:
        """Daily bars that cover the lookback before `first` up to the day before `last`."""
        return self.bars(self._history(symbol, first, last, lookback))

    def daily_histories(self, symbol: str, periods: Sequence[tuple[date, date]], lookback: int) -> list[MarketDataResult]:
        """Like `daily_history` for several periods that will be compared, so one source must supply them all."""
        reasons: list[str] = []
        for source in self.sources:
            alone = MarketDataRouter([source], self.clock, self.cache, symbols=self._symbols)
            alone._down = self._down
            try:
                return [alone.daily_history(symbol, first, last, lookback) for first, last in periods]
            except DataUnavailable as exc:
                reasons += exc.reasons
        raise DataUnavailable("No single source has prices for both periods, so they cannot be compared.", reasons, "INSUFFICIENT_COVERAGE")

    def minute_day(self, symbol: str, day: date, only: Span | None = None) -> MarketDataResult:
        """All one-minute bars that belong to a trade date, from 20:00 the evening before."""
        return self.bars(self._day(symbol, day), only)

    def daily_range(self, symbol: str, first: date, last: date) -> MarketDataResult:
        return self.bars(BarRequest(symbol, Interval.DAILY, midnight(first), midnight(last + timedelta(days=1))))

    # ---- many symbols at once
    def minute_days(self, wanted: Mapping[tuple[str, date], Span | None]) -> dict[tuple[str, date], MarketDataResult | DataUnavailable]:
        """What `minute_day` gives for many symbols and days, each with the part that is needed, or the reason why there are no prices. This takes few requests to
        the provider and few questions to the database."""
        symbols: dict[date, list[str]] = defaultdict(list)
        for symbol, day in wanted:
            symbols[day].append(symbol)
        self.prepare_minutes(symbols)
        return self._many({(symbol, day): (self._day(symbol, day), only) for (symbol, day), only in wanted.items()})

    def daily_history_by_symbol(self, periods: Mapping[str, tuple[date, date]], lookback: int) -> dict[str, MarketDataResult | DataUnavailable]:
        """The same for `daily_history`: symbol -> first and last day."""
        self.prepare_daily(periods, lookback)
        return self._many({symbol: (self._history(symbol, first, last, lookback), None) for symbol, (first, last) in periods.items()})

    def _many[K](self, wanted: Mapping[K, tuple[BarRequest, Span | None]]) -> dict[K, MarketDataResult | DataUnavailable]:
        out: dict[K, MarketDataResult | DataUnavailable] = {}
        found = self._stored(wanted)
        for key, (request, only) in wanted.items():
            try:
                out[key] = found[key] if key in found else self.bars(request, only)
            except DataUnavailable as exc:
                out[key] = exc
        return out

    def _stored[K](self, wanted: Mapping[K, tuple[BarRequest, Span | None]]) -> dict[K, MarketDataResult]:
        """What the cache has from the first suitable source. This only saves time and never fails, like `_prepare`: `bars` decides about everything else."""
        out: dict[K, MarketDataResult] = {}
        if self.cache is None:
            return out
        try:
            group: dict[int, dict[K, tuple[BarRequest, Span | None]]] = defaultdict(dict)
            for key, (request, only) in wanted.items():
                if (first := self._first_suitable(request)) is not None:
                    group[first][key] = self._enough(self.sources[first], request, only), only
            for i, of_source in group.items():
                results = self.cache.find_many(self.sources[i], list(of_source.values()))
                out |= {key: x for (key, (_, only)), x in zip(of_source.items(), results) if x is not None and (x.bars or only)}
        except Exception:
            log.warning("Stored prices could not be read together. They are read one by one.", exc_info=True)
        return out

    def _first_suitable(self, request: BarRequest) -> int | None:
        return next((i for i, s in enumerate(self.sources) if s.unsuitable(self._own(s, request)) is None), None)

    def prepare_minutes(self, days: Mapping[date, Collection[str]]) -> None:
        """Load the one-minute bars of many symbols and days into the cache, where `minute_day` finds them."""
        self._prepare(self._day(symbol, day) for day, symbols in days.items() for symbol in dict.fromkeys(symbols))

    def prepare_daily(self, periods: Mapping[str, tuple[date, date]], lookback: int) -> None:
        """The same for `daily_history`: symbol -> first and last day."""
        self._prepare(self._history(symbol, first, last, lookback) for symbol, (first, last) in periods.items())

    def _prepare(self, requests: Iterable[BarRequest]) -> None:
        """This only saves time and never fails. What is not in the cache afterwards is loaded one by one, and a problem is reported there."""
        if self.cache is None or not any(hasattr(s, "fetch_many") for s in self.sources):
            return
        try:
            wanted: dict[int, list[BarRequest]] = defaultdict(list)
            for request in requests:
                first = self._first_suitable(request)
                if first is not None and hasattr(self.sources[first], "fetch_many"):
                    wanted[first].append(request)
            with self._loading:                 # The blotter and an analysis can need the same prices at the same moment. The second one then finds them stored
                for i, group in wanted.items():
                    missing = self._not_stored(self.sources[i], group)
                    if len(missing) > 1:
                        self._load_many(self.sources[i], missing)
        except Exception:
            log.warning("Loading many symbols at once failed. They are loaded one by one.", exc_info=True)

    def _not_stored(self, source: MarketDataSource, requests: list[BarRequest]) -> list[BarRequest]:
        enough = {self._enough(source, r): r for r in requests}
        return [enough[x] for x in self.cache.missing(source, list(enough))]

    def _load_many(self, source: ManySymbolsSource, requests: list[BarRequest]) -> None:
        names = {self._own(source, r).symbol: r.symbol for r in requests}

        def load(batch: list[BarRequest]) -> None:
            try:
                self._check_pause(source)
                self.cache.save([replace(result, symbol=names[result.symbol]) for result in source.fetch_many(batch)])
            except Exception as exc:
                self._note(source, exc)
                log.warning("%s: %d symbols could not be loaded together: %s", source.provider, len(batch), exc)

        with ThreadPoolExecutor(AT_ONCE, "prices") as pool:
            list(pool.map(load, source.batches([self._own(source, r) for r in requests])))

    def latest(self, symbol: str) -> LatestPrice:
        if self._latest is None:
            raise DataUnavailable("Latest prices need Alpaca keys", ["Alpaca IEX: not configured"])
        return replace(self._latest.latest(self._provider_symbol(self._latest.provider, symbol)), symbol=symbol)
