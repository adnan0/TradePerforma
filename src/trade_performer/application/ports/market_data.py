"""Contract between the application and market-data sources (TIP Section 6.4)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from trade_performer.domain.models import Bar
from trade_performer.domain.services.sessions import SessionClock

from ..errors import DataUnavailable


class Interval(StrEnum):
    DAILY = "1d"
    MINUTE = "1m"


@dataclass(frozen=True, slots=True)
class BarRequest:
    """`start` is included and `end` is not. Daily bars are stamped at 00:00 UTC of their trade date."""
    symbol: str
    interval: Interval
    start: datetime
    end: datetime


@dataclass(slots=True)
class MarketDataResult:
    symbol: str
    interval: Interval
    provider: str
    dataset: str
    schema: str
    adjustment_mode: str                    # "none" or "splits"
    coverage_label: str
    display_allowed: bool
    requested_start: datetime
    requested_end: datetime
    bars: list[Bar]
    retrieved_at: datetime
    warnings: tuple[str, ...] = ()
    reference_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class LatestPrice:
    symbol: str
    price: Decimal
    at: datetime
    provider: str
    coverage_label: str


class MarketDataSource(Protocol):
    """One provider dataset. The router tries sources in order."""
    provider: str
    dataset: str

    def unsuitable(self, request: BarRequest) -> str | None:
        """Why this source cannot serve the request, or None when it can."""

    def fetch(self, request: BarRequest) -> MarketDataResult:
        """The bars of the request. `requested_end` is earlier than asked when the provider does not have the last part yet."""


class DelayedSource(MarketDataSource, Protocol):
    """A source that does not have the latest prices yet."""

    def complete_until(self) -> datetime:
        """Nothing is missing before this moment."""


class ManySymbolsSource(MarketDataSource, Protocol):
    """A source that can load many requests together, for example many symbols in one answer or many days from one file."""

    def batches(self, requests: Sequence[BarRequest]) -> list[list[BarRequest]]:
        """The requests in groups that are quick to load together. All have the same interval."""

    def fetch_many(self, batch: Sequence[BarRequest]) -> list[MarketDataResult]:
        """The results of one group, each exactly as `fetch` would give it. What has no bars or is not certain is left out, and `fetch` decides."""


type Span = tuple[datetime, datetime]


class BarCache(Protocol):
    def find(self, source: MarketDataSource, request: BarRequest, only: Span | None = None) -> MarketDataResult | None:
        """The stored result that covers the request. `only` limits which of its bars are loaded."""

    def find_many(self, source: MarketDataSource, wanted: Sequence[tuple[BarRequest, Span | None]]) -> list[MarketDataResult | None]:
        """What `find` gives for each of them, which is much faster than one by one."""

    def save(self, results: Sequence[MarketDataResult]) -> None:
        """Store them together, which is much faster than one by one. Each gets its `reference_id`."""

    def missing(self, source: MarketDataSource, requests: Sequence[BarRequest]) -> list[BarRequest]:
        """The requests that have no stored result."""


class StockPrices(Protocol):
    """The prices of one symbol. Raises DataUnavailable with the reasons when there are none."""

    def daily_range(self, symbol: str, first: date, last: date) -> MarketDataResult: ...

    def minute_day(self, symbol: str, day: date, only: Span | None = None) -> MarketDataResult:
        """All one-minute bars that belong to a trade date, from 20:00 the evening before. `only` is the part that the caller needs."""


class MarketPrices(StockPrices, Protocol):
    """All sources together, as the use cases ask for prices. The adapter is `infrastructure/market_data/router.py`. One source serves a whole request, and the
    result says which one. When many prices are asked for, DataUnavailable is not raised but stands in the place of a result."""
    clock: SessionClock
    sources: Sequence[MarketDataSource]         # Empty when no provider is set up

    def latest(self, symbol: str) -> LatestPrice: ...

    def daily_histories(self, symbol: str, periods: Sequence[tuple[date, date]], lookback: int) -> list[MarketDataResult]:
        """For periods that will be compared, all from one source. Each covers `lookback` trading days before its first day up to the day before its last day.
        Raises DataUnavailable when no source has all of them."""

    def daily_history_by_symbol(self, periods: Mapping[str, tuple[date, date]], lookback: int) -> dict[str, MarketDataResult | DataUnavailable]:
        """The same for many symbols with one period each: symbol -> first and last day."""

    def minute_days(self, wanted: Mapping[tuple[str, date], Span | None]) -> dict[tuple[str, date], MarketDataResult | DataUnavailable]:
        """Like `minute_day`, for many symbols and days, each with the part that is needed."""
