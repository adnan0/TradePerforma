"""Port for stored analyses and their results. The adapter is `infrastructure/persistence/run_store.py`."""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from trade_performer.domain.enums import RunType
from trade_performer.domain.models import FORMULA_VERSION, Finding, MetricResult, RegimeResult, Trade


@dataclass(frozen=True, slots=True)
class StoredRun:
    run_id: UUID
    session_id: UUID
    run_type: str
    import_ids: list[UUID]
    parameters: dict[str, Any]
    formula_version: str
    status: str
    warnings: list[str]
    started_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class StoredMetric:
    """A figure for a whole run, for a group, or for one trade."""
    trade_id: UUID | None
    metric_name: str
    group_by: str | None
    group_value: str | None
    value: Decimal | None
    unit: str
    status: str
    basis: str | None
    sample_size: int
    benchmark: str | None
    warnings: list[str]


@dataclass(frozen=True, slots=True)
class StoredTrade:
    trade_id: UUID
    regime_id: UUID | None
    symbol: str
    direction: str
    quantity: Decimal
    entry_at: datetime
    exit_at: datetime | None
    exit_trade_date: date | None
    avg_entry: Decimal
    avg_exit: Decimal | None
    gross_pnl: Decimal | None
    fees: Decimal | None
    net_pnl: Decimal | None
    entry_bucket: str | None
    broker: str | None
    strategy_id: str | None
    execution_type: str
    status: str


@dataclass(frozen=True, slots=True)
class StoredRegime:
    """The market trend of a symbol on one day."""
    regime_id: UUID
    symbol: str
    trade_date: date
    label: str
    reason: str


@dataclass(frozen=True, slots=True)
class StoredFinding:
    trade_id: UUID | None                       # None for a finding about several trades
    strategy_id: str | None
    finding_type: str
    severity: str
    message: str
    evidence: dict[str, Any]
    rule_parameters: dict[str, Any]


@dataclass(frozen=True, slots=True)
class PriceSource:
    """Where the prices of a run come from."""
    symbol: str
    interval: str
    provider: str
    dataset: str
    coverage_label: str
    adjustment_mode: str
    returned_start: datetime | None
    returned_end: datetime | None
    warnings: list[str]


@dataclass(frozen=True, slots=True)
class RunContents:
    run: StoredRun
    metrics: list[StoredMetric]
    trades: list[StoredTrade]                   # In order of entry
    regimes: list[StoredRegime]
    findings: list[StoredFinding]               # Those to review first
    sources: list[PriceSource]
    is_synthetic: bool                          # At least one of its trades is demo data
    openings: Mapping[UUID, UUID] = field(default_factory=dict)                 # By trade_id: the fill that opened it, as long as that fill is stored


@dataclass(frozen=True, slots=True)
class NewRun:
    run_id: UUID
    session_id: UUID
    run_type: RunType
    import_ids: list[UUID]
    parameters: dict[str, Any]
    warnings: list[str]
    started_at: datetime
    finished_at: datetime
    event_id: UUID | None = None
    formula_version: str = FORMULA_VERSION


@dataclass(frozen=True, slots=True)
class NewResults:
    trades: Sequence[Trade]
    metrics: Sequence[MetricResult]
    findings: Sequence[Finding]
    regimes: Mapping[UUID, RegimeResult]        # By trade_id
    daily_prices: Mapping[str, UUID | None] = field(default_factory=dict)       # Of each symbol: the stored prices that its market trend comes from


class RunStore(Protocol):
    """Where a method takes a session, it raises WrongSession when the run belongs to another one."""

    def run(self, session_id: UUID, run_id: UUID) -> StoredRun: ...

    def runs(self, session_id: UUID) -> list[StoredRun]:
        """Of every kind, the newest first."""

    def contents(self, session_id: UUID, run_id: UUID) -> RunContents: ...

    def save(self, run: NewRun, results: NewResults | None = None) -> None:
        """All or nothing."""

    # ---- parts of a run
    def metrics(self, run_id: UUID, names: Collection[str], group_by: str | None = None) -> list[StoredMetric]:
        """Those of the whole run, or of the groups of one split."""

    def exit_days(self, run_id: UUID) -> list[date]:
        """Of its closed trades."""

    def period(self, run_id: UUID) -> tuple[datetime, datetime] | None:
        """The first entry, and the last exit, or the entry of a trade that is still open. None when the run has no trades."""

    def entry_times(self, run_id: UUID, symbol: str) -> list[datetime]: ...

    def closed_trades(self, run_id: UUID, symbol: str, start: date, end: date, names: Collection[str]) -> list[tuple[StoredTrade, dict[str, StoredMetric]]]:
        """In one symbol, by exit day and in order of entry, each with its own figures of these names."""

    def findings(self, run_id: UUID, symbol: str | None = None, start: date | None = None, end: date | None = None) -> list[StoredFinding]:
        """With a symbol, those of its single trades with an exit day in the period."""
