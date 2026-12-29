"""Read a stored run for display. Nothing is calculated here except the running total and drawdown drawn in the charts."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from trade_performer.domain.enums import RunType
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database


@dataclass(slots=True)
class RunView:
    run: t.AnalysisRun
    metrics: list[t.ExecutionMetric]                # For the whole run and for groups
    trade_metrics: dict[UUID, dict[str, t.ExecutionMetric]]
    trades: list[t.TradeRow]
    regimes: dict[UUID, t.MarketRegime]             # By regime_id
    findings: list[t.StrategyAudit]
    sources: list[t.MarketDataReference]
    is_synthetic: bool

    @property
    def basis(self) -> str:
        return self.run.parameters["basis"]

    def metric(self, name: str) -> t.ExecutionMetric | None:
        return next((m for m in self.metrics if m.metric_name == name and m.group_by is None), None)

    def groups(self, group_by: str) -> dict[str, dict[str, t.ExecutionMetric]]:
        out: dict[str, dict[str, t.ExecutionMetric]] = {}
        for m in self.metrics:
            if m.group_by == group_by:
                out.setdefault(m.group_value, {})[m.metric_name] = m
        return out

    def series(self) -> list[tuple[t.TradeRow, Decimal, Decimal]]:
        """Closed trades in exit order with the running total and the fall below its earlier peak."""
        total = peak = Decimal(0)
        out = []
        for x in sorted((x for x in self.trades if x.status == "CLOSED"), key=lambda x: (x.exit_at, str(x.trade_id))):
            total += x.net_pnl if self.basis == "NET" else x.gross_pnl
            peak = max(peak, total)
            out.append((x, total, total - peak))
        return out


def load_run(db: Database, session_id: UUID, run_id: UUID) -> RunView:
    with db.session() as s:
        run = repo.get_run(s, run_id, session_id)
        metrics = s.scalars(select(t.ExecutionMetric).where(t.ExecutionMetric.run_id == run_id)).all()
        trades = list(s.scalars(select(t.TradeRow).where(t.TradeRow.run_id == run_id).order_by(t.TradeRow.entry_at)))
        regimes = s.scalars(select(t.MarketRegime).where(t.MarketRegime.regime_id.in_({x.regime_id for x in trades if x.regime_id})))
        findings = list(s.scalars(select(t.StrategyAudit).where(t.StrategyAudit.run_id == run_id).order_by(
            t.StrategyAudit.severity.desc(), t.StrategyAudit.finding_type, t.StrategyAudit.created_at)))
        refs = [UUID(x) for x in run.parameters.get("market_data", [])]
        sources = list(s.scalars(select(t.MarketDataReference).where(t.MarketDataReference.reference_id.in_(refs))))
        synthetic = bool(s.scalar(                          # From the trades in the run: a selection can leave out the demo file of a mixed session
            select(t.DataImport.import_id).join(t.ExecutionRow, t.ExecutionRow.import_id == t.DataImport.import_id)
            .join(t.TradeExecution, t.TradeExecution.execution_id == t.ExecutionRow.execution_id).join(t.TradeRow, t.TradeRow.trade_id == t.TradeExecution.trade_id)
            .where(t.TradeRow.run_id == run_id, t.DataImport.is_synthetic).limit(1)))
        by_trade: dict[UUID, dict[str, t.ExecutionMetric]] = {}
        for m in metrics:
            if m.trade_id:
                by_trade.setdefault(m.trade_id, {})[m.metric_name] = m
        return RunView(run, [m for m in metrics if m.trade_id is None], by_trade, trades, {r.regime_id: r for r in regimes}, findings, sources, synthetic)


def trade_runs(db: Database, session_id: UUID) -> list[t.AnalysisRun]:
    with db.session() as s:
        return [r for r in repo.list_runs(s, session_id) if r.run_type == RunType.TRADE_ANALYSIS.value]
