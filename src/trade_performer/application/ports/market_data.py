"""Contract between the application and market-data sources (TIP Section 6.4)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from trade_performer.domain.models import Bar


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

    def fetch(self, request: BarRequest) -> MarketDataResult: ...


type Span = tuple[datetime, datetime]


class BarCache(Protocol):
    def find(self, source: MarketDataSource, request: BarRequest, only: Span | None = None) -> MarketDataResult | None:
        """The stored result that covers the request. `only` limits which of its bars are loaded."""

    def save(self, result: MarketDataResult) -> MarketDataResult: ...
