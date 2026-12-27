"""Choose a source for each request, use the cache first, and never hide which source was used."""
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta

from trade_performer.application.errors import DataUnavailable
from trade_performer.application.ports.market_data import (
    BarCache,
    BarRequest,
    Interval,
    LatestPrice,
    MarketDataResult,
    MarketDataSource,
    Span,
)
from trade_performer.domain.services.sessions import POST_CLOSE, SessionClock

from .sources import midnight

log = logging.getLogger(__name__)


class MarketDataRouter:
    def __init__(self, sources: Sequence[MarketDataSource], clock: SessionClock, cache: BarCache | None = None, latest=None,
                 symbols: Mapping[tuple[str, str], str] | None = None):
        self.sources, self.clock, self.cache, self._latest = list(sources), clock, cache, latest
        self._symbols = symbols or {}

    def _provider_symbol(self, provider: str, symbol: str) -> str:
        return self._symbols.get((provider, symbol), symbol)

    def bars(self, request: BarRequest, only: Span | None = None) -> MarketDataResult:
        """One source serves the whole range, so prices from different sources are never mixed.

        `only` is the part the caller needs. The whole range is still fetched and stored, and stored bars outside `only` are not loaded.
        """
        reasons, code = [], None
        for source in self.sources:
            label = f"{source.provider} {source.dataset}"
            own = replace(request, symbol=self._provider_symbol(source.provider, request.symbol))
            reason = source.unsuitable(own)
            if reason is None:
                try:
                    cached = self.cache.find(source, request, only) if self.cache else None
                    result = cached or replace(source.fetch(own), symbol=request.symbol)
                    if result.bars or (cached and only):
                        return result if cached or not self.cache else self.cache.save(result)
                    reason = "No bars were returned for this range"
                except DataUnavailable as exc:
                    reason, code = exc.message, exc.code
            reasons.append(f"{label}: {reason}")
        log.info("No market data for %s %s: %s", request.symbol, request.interval, "; ".join(reasons))
        if not self.sources:
            reasons = ["No market-data source is configured"]
        raise DataUnavailable(f"No suitable market data for {request.symbol} ({request.interval} bars)", reasons,
                              code if len(self.sources) == 1 else None)

    def daily_history(self, symbol: str, first: date, last: date, lookback: int) -> MarketDataResult:
        """Daily bars that cover the lookback before `first` up to the day before `last`."""
        return self.bars(BarRequest(symbol, Interval.DAILY, midnight(self.clock.session_offset(first, -lookback)), midnight(last)))

    def daily_histories(self, symbol: str, periods: Sequence[tuple[date, date]], lookback: int) -> list[MarketDataResult]:
        """Like `daily_history` for several periods that will be compared, so one source must supply them all."""
        reasons: list[str] = []
        for source in self.sources:
            alone = MarketDataRouter([source], self.clock, self.cache, symbols=self._symbols)
            try:
                return [alone.daily_history(symbol, first, last, lookback) for first, last in periods]
            except DataUnavailable as exc:
                reasons += exc.reasons
        raise DataUnavailable("No single source has prices for both periods, so they cannot be compared.", reasons, "INSUFFICIENT_COVERAGE")

    def minute_day(self, symbol: str, day: date, only: Span | None = None) -> MarketDataResult:
        """All one-minute bars that belong to a trade date, from 20:00 the evening before."""
        start, end = (datetime.combine(d, POST_CLOSE, self.clock.tz) for d in (day - timedelta(days=1), day))
        return self.bars(BarRequest(symbol, Interval.MINUTE, start, end), only)

    def daily_range(self, symbol: str, first: date, last: date) -> MarketDataResult:
        return self.bars(BarRequest(symbol, Interval.DAILY, midnight(first), midnight(last + timedelta(days=1))))

    def latest(self, symbol: str) -> LatestPrice:
        if self._latest is None:
            raise DataUnavailable("Latest prices need Alpaca keys", ["Alpaca IEX: not configured"])
        return replace(self._latest.latest(self._provider_symbol(self._latest.provider, symbol)), symbol=symbol)


