"""Read stored runs for display. Nothing is calculated here except the running total and drawdown drawn in the charts."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from trade_performer.domain.enums import RunType

from ..ports.runs import PriceSource, RunStore, StoredFinding, StoredMetric, StoredRegime, StoredRun, StoredTrade


@dataclass(slots=True)
class RunView:
    run: StoredRun
    metrics: list[StoredMetric]                     # For the whole run and for groups
    trade_metrics: dict[UUID, dict[str, StoredMetric]]
    trades: list[StoredTrade]
    regimes: dict[UUID, StoredRegime]               # By regime_id
    findings: list[StoredFinding]
    sources: list[PriceSource]
    is_synthetic: bool

    @property
    def basis(self) -> str:
        return self.run.parameters["basis"]

    def metric(self, name: str) -> StoredMetric | None:
        return next((m for m in self.metrics if m.metric_name == name and m.group_by is None), None)

    def groups(self, group_by: str) -> dict[str, dict[str, StoredMetric]]:
        out: dict[str, dict[str, StoredMetric]] = {}
        for m in self.metrics:
            if m.group_by == group_by:
                out.setdefault(m.group_value, {})[m.metric_name] = m
        return out

    def series(self) -> list[tuple[StoredTrade, Decimal, Decimal]]:
        """Closed trades in exit order with the running total and the fall below its earlier peak."""
        total = peak = Decimal(0)
        out = []
        for x in sorted((x for x in self.trades if x.status == "CLOSED"), key=lambda x: (x.exit_at, str(x.trade_id))):
            total += x.net_pnl if self.basis == "NET" else x.gross_pnl
            peak = max(peak, total)
            out.append((x, total, total - peak))
        return out

    def before_drawdown(self) -> StoredTrade | None:
        """The trade that reached the peak from which the results fell the most. None when they fell from the start, or never."""
        data = self.series()
        worst = min(range(len(data)), key=lambda i: data[i][2], default=0)
        if not data or not data[worst][2]:
            return None
        peak = data[worst][1] - data[worst][2]
        return next((x for x, total, _ in data[:worst] if total == peak), None) if peak else None


class ReadRuns:
    def __init__(self, store: RunStore):
        self._store = store

    def list(self, session_id: UUID) -> list[StoredRun]:
        """The analyses and the event comparisons of a session. The newest comes first."""
        return self._store.runs(session_id)

    def analyses(self, session_id: UUID) -> list[StoredRun]:
        return [r for r in self._store.runs(session_id) if r.run_type == RunType.TRADE_ANALYSIS.value]

    def view(self, session_id: UUID, run_id: UUID) -> RunView:
        x = self._store.contents(session_id, run_id)
        by_trade: dict[UUID, dict[str, StoredMetric]] = {}
        for m in x.metrics:
            if m.trade_id:
                by_trade.setdefault(m.trade_id, {})[m.metric_name] = m
        return RunView(x.run, [m for m in x.metrics if m.trade_id is None], by_trade, x.trades, {r.regime_id: r for r in x.regimes}, x.findings, x.sources, x.is_synthetic)
