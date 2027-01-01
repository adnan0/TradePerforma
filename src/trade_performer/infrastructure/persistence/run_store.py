"""Analyses and their results in PostgreSQL: the adapter for the port `RunStore`."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from trade_performer.application.jsonable import jsonable
from trade_performer.application.ports.runs import (
    NewResults,
    NewRun,
    PriceSource,
    RunContents,
    StoredFinding,
    StoredMetric,
    StoredRegime,
    StoredRun,
    StoredTrade,
)
from trade_performer.domain.enums import Severity

from . import repository as repo
from . import tables as t
from .database import Database


class SqlRunStore:
    def __init__(self, db: Database):
        self._db = db

    def run(self, session_id: UUID, run_id: UUID) -> StoredRun:
        with self._db.session() as s:
            return repo.get_run(s, run_id, session_id)

    def runs(self, session_id: UUID) -> list[StoredRun]:
        with self._db.session() as s:
            return repo.list_runs(s, session_id)

    def contents(self, session_id: UUID, run_id: UUID) -> RunContents:
        m, x, f = t.ExecutionMetric, t.TradeRow, t.StrategyAudit
        with self._db.session() as s:
            run = repo.get_run(s, run_id, session_id)
            metrics = repo.read(s, StoredMetric, m, m.run_id == run_id)
            trades = repo.read(s, StoredTrade, x, x.run_id == run_id, order_by=(x.entry_at, x.symbol, x.trade_id))
            regimes = repo.read(s, StoredRegime, t.MarketRegime, t.MarketRegime.regime_id.in_({x.regime_id for x in trades if x.regime_id}))
            place = {one.trade_id: i for i, one in enumerate(trades)}   # All findings of a run are written at the same moment, so only their trades have an order
            findings = sorted(repo.read(s, StoredFinding, f, f.run_id == run_id, order_by=(f.message, f.audit_id)),
                              key=lambda one: (one.severity != Severity.WARNING, one.finding_type, place.get(one.trade_id, len(place))))
            sources = repo.read(s, PriceSource, t.MarketDataReference, t.MarketDataReference.reference_id.in_([UUID(i) for i in run.parameters.get("market_data", [])]))
            synthetic = bool(s.scalar(                          # From the trades in the run: a selection can leave out the demo file of a mixed session
                select(t.DataImport.import_id).join(t.ExecutionRow, t.ExecutionRow.import_id == t.DataImport.import_id)
                .join(t.TradeExecution, t.TradeExecution.execution_id == t.ExecutionRow.execution_id).join(x, x.trade_id == t.TradeExecution.trade_id)
                .where(x.run_id == run_id, t.DataImport.is_synthetic).limit(1)))
            fill, part = t.ExecutionRow, t.TradeExecution
            openings = {}
            for trade_id, fill_id in s.execute(select(part.trade_id, part.execution_id).join(x, x.trade_id == part.trade_id).join(fill, fill.execution_id == part.execution_id)
                                               .where(x.run_id == run_id, part.role == "ENTRY").order_by(fill.executed_at, fill.execution_id)):
                openings.setdefault(trade_id, fill_id)
        return RunContents(run, metrics, trades, regimes, findings, sources, synthetic, openings)

    # ---- parts of a run
    def metrics(self, run_id: UUID, names: Collection[str], group_by: str | None = None) -> list[StoredMetric]:
        m = t.ExecutionMetric
        with self._db.session() as s:
            return repo.read(s, StoredMetric, m, m.run_id == run_id, m.trade_id.is_(None), m.metric_name.in_(names),
                             m.group_by == group_by if group_by else m.group_by.is_(None))

    def exit_days(self, run_id: UUID) -> list[date]:
        x = t.TradeRow
        with self._db.session() as s:
            return list(s.scalars(select(x.exit_trade_date).where(x.run_id == run_id, x.exit_trade_date.is_not(None))))

    def period(self, run_id: UUID) -> tuple[datetime, datetime] | None:
        x = t.TradeRow
        with self._db.session() as s:
            first, last = s.execute(select(func.min(x.entry_at), func.max(func.coalesce(x.exit_at, x.entry_at))).where(x.run_id == run_id)).one()
        return None if first is None else (first, last)

    def entry_times(self, run_id: UUID, symbol: str) -> list[datetime]:
        x = t.TradeRow
        with self._db.session() as s:
            return list(s.scalars(select(x.entry_at).where(x.run_id == run_id, x.symbol == symbol)))

    def closed_trades(self, run_id: UUID, symbol: str, start: date, end: date, names: Collection[str]) -> list[tuple[StoredTrade, dict[str, StoredMetric]]]:
        m, x, measures = t.ExecutionMetric, t.TradeRow, defaultdict(dict)
        with self._db.session() as s:
            trades = repo.read(s, StoredTrade, x, x.run_id == run_id, x.symbol == symbol, x.exit_trade_date.between(start, end), order_by=(x.entry_at, x.symbol, x.trade_id))
            for r in repo.read(s, StoredMetric, m, m.trade_id.in_([one.trade_id for one in trades]), m.metric_name.in_(names)):
                measures[r.trade_id][r.metric_name] = r
        return [(one, measures[one.trade_id]) for one in trades]

    def findings(self, run_id: UUID, symbol: str | None = None, start: date | None = None, end: date | None = None) -> list[StoredFinding]:
        f, x = t.StrategyAudit, t.TradeRow
        of_symbol = [f.trade_id.in_(select(x.trade_id).where(x.run_id == run_id, x.symbol == symbol, x.exit_trade_date.between(start, end)))] if symbol else []
        with self._db.session() as s:
            return repo.read(s, StoredFinding, f, f.run_id == run_id, *of_symbol)

    # ---- storing
    def save(self, run: NewRun, results: NewResults | None = None) -> None:
        with self._db.session() as s:
            s.add(t.AnalysisRun(run_id=run.run_id, session_id=run.session_id, run_type=run.run_type.value, import_ids=run.import_ids, event_id=run.event_id,
                                parameters=run.parameters, formula_version=run.formula_version, status="COMPLETED", warnings=run.warnings,
                                started_at=run.started_at, finished_at=run.finished_at))
            if results:
                s.flush()
                self._add_results(s, run.run_id, results)

    def _add_results(self, s: Session, run_id: UUID, r: NewResults) -> None:
        regime_ids = self._add_regimes(s, run_id, r)
        repo.bulk_insert(s, t.TradeRow, [{
            "trade_id": x.trade_id, "run_id": run_id, "regime_id": regime_ids.get((x.symbol, x.entry_trade_date)), "symbol": x.symbol,
            "direction": x.direction.value, "quantity": x.quantity, "entry_at": x.entry_at, "exit_at": x.exit_at,
            "exit_trade_date": x.exit_trade_date, "avg_entry": x.avg_entry, "avg_exit": x.avg_exit, "gross_pnl": x.gross_pnl,
            "fees": x.fees, "net_pnl": x.net_pnl, "entry_bucket": x.entry_bucket.value if x.entry_bucket else None, "broker": x.broker,
            "strategy_id": x.strategy_id, "execution_type": x.execution_type.value, "status": x.status.value} for x in r.trades])
        repo.bulk_insert(s, t.TradeExecution, [
            {"trade_id": x.trade_id, "execution_id": f.execution.execution_id, "role": role, "quantity": f.quantity}
            for x in r.trades for role, fills in (("ENTRY", x.entries), ("EXIT", x.exits)) for f in fills])
        repo.bulk_insert(s, t.ExecutionMetric, [{
            "run_id": run_id, "trade_id": k.trade_id, "metric_name": k.metric_name, "group_by": k.group_by, "group_value": k.group_value,
            "value": k.value, "unit": k.unit, "status": k.status.value, "basis": k.basis.value if k.basis else None,
            "sample_size": k.sample_size, "benchmark": k.benchmark, "warnings": list(k.warnings)} for k in r.metrics])
        repo.bulk_insert(s, t.StrategyAudit, [{
            "run_id": run_id, "trade_id": f.trade_ids[0] if len(f.trade_ids) == 1 else None, "strategy_id": f.strategy_id,
            "finding_type": f.finding_type.value, "severity": f.severity.value, "message": f.message,
            "evidence": jsonable({**f.evidence, "trade_ids": list(f.trade_ids)}), "rule_parameters": jsonable(f.rule_parameters)} for f in r.findings])

    @staticmethod
    def _add_regimes(s: Session, run_id: UUID, r: NewResults) -> dict[tuple[str, date], UUID]:
        """The market trend of each symbol and day. One that is stored already, from the same prices and with the same result, is used again."""
        k, wanted = t.MarketRegime, {(v.symbol, v.trade_date): v for v in r.regimes.values()}
        if not wanted:
            return {}
        stored = {(x.symbol, x.trade_date, x.method_version, x.reference_id): x for x in s.scalars(select(k).where(
            k.symbol.in_({symbol for symbol, _ in wanted}), k.trade_date.in_({day for _, day in wanted})))}
        ids: dict[tuple[str, date], UUID] = {}
        new = []
        for key, x in wanted.items():
            values = {"label": x.label.value, "sma_fast": x.sma_fast, "sma_slow": x.sma_slow, "rsi": x.rsi, "volatility_score": x.volatility_score,
                      "volatility_state": x.volatility_state.value}
            ref = r.daily_prices.get(x.symbol)
            old = stored.get((*key, x.method_version, ref))
            if old is not None and all(getattr(old, name) == v for name, v in values.items()):
                ids[key] = old.regime_id
                continue
            # Different indicator settings on the same data are a different method.
            ids[key] = uuid4()
            new.append({"regime_id": ids[key], "reference_id": ref, "symbol": x.symbol, "trade_date": x.trade_date, "reason": x.reason,
                        "method_version": x.method_version if old is None else f"{x.method_version}+{run_id}", **values})
        repo.bulk_insert(s, k, new)
        return ids
