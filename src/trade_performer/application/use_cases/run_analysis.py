"""Run the deterministic analysis and store the result (SRS Section 8, TIP Section 6.5)."""
from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select

from trade_performer.domain.config import AnalysisConfig
from trade_performer.domain.enums import MetricStatus, PnlBasis, Regime, RunType, TradeStatus
from trade_performer.domain.models import (
    FORMULA_VERSION,
    Bar,
    DailyBar,
    Fill,
    Finding,
    MetricResult,
    RegimeResult,
    Trade,
)
from trade_performer.domain.services import metrics as m
from trade_performer.domain.services.execution_quality import (
    BarSeries,
    Measure,
    TradeQuality,
    assess_trade,
    planned_risk_reward,
)
from trade_performer.domain.services.findings import FindingContext, alignment_summary, evaluate
from trade_performer.domain.services.regime import classify_regime
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.domain.services.trade_builder import build_trades
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database

from ..errors import AppError, DataUnavailable
from ..ports.market_data import Interval, MarketDataResult

log = logging.getLogger(__name__)

GROUPS = {
    "broker": lambda x: x.broker,
    "strategy": lambda x: x.strategy_id,
    "execution_type": lambda x: x.execution_type.value,
    "session": lambda x: x.entry_bucket.value if x.entry_bucket else None,
    "peak_hour": lambda x: None if x.entry_bucket is None else "PEAK" if x.entry_bucket.is_peak else "OFF_PEAK",
    "direction": lambda x: x.direction.value,
    "symbol": lambda x: x.symbol,
}
# Name -> (field of TradeQuality, unit, benchmark)
QUALITY = {
    "arrival_slippage_bps": ("slippage_bps", "bps", "last completed one-minute bar before the order"),
    "price_improvement_bps": ("price_improvement_bps", "bps", "limit price"),
    "entry_timing_score": ("entry_timing", "score", "30-minute window around the fill"),
    "exit_timing_score": ("exit_timing", "score", "30-minute window around the fill"),
    "slippage_score": ("slippage_score", "score", None),
    "efficiency_score": ("efficiency_score", "score", None),
}


@dataclass(frozen=True, slots=True)
class AnalysisFilter:
    start: date | None = None                   # By exit trade date, or entry trade date for open trades
    end: date | None = None
    symbols: tuple[str, ...] = ()
    brokers: tuple[str, ...] = ()
    strategies: tuple[str, ...] = ()
    sessions: tuple[str, ...] = ()
    execution_types: tuple[str, ...] = ()
    directions: tuple[str, ...] = ()
    trades: tuple[str, ...] = ()                # Trades chosen in the blotter, each by the execution_id that opened it

    def accepts(self, x: Trade) -> bool:
        day = x.exit_trade_date or x.entry_trade_date
        return ((self.start is None or day >= self.start) and (self.end is None or day <= self.end)
                and (not self.symbols or x.symbol in self.symbols) and (not self.brokers or x.broker in self.brokers)
                and (not self.strategies or x.strategy_id in self.strategies)
                and (not self.sessions or (x.entry_bucket and x.entry_bucket.value in self.sessions))
                and (not self.execution_types or x.execution_type.value in self.execution_types)
                and (not self.directions or x.direction.value in self.directions)
                and (not self.trades or str(x.first.execution_id) in self.trades))

    @classmethod
    def from_dict(cls, stored: dict) -> AnalysisFilter:
        """From the parameters of a saved run."""
        days = {k: date.fromisoformat(str(stored[k])) for k in ("start", "end") if stored.get(k)}
        return cls(**{k: tuple(v) for k, v in stored.items() if k not in ("start", "end")}, **days)

    def as_dict(self) -> dict:
        return {k: v for k in self.__slots__ if (v := getattr(self, k))}


@dataclass(slots=True)
class AnalysisResult:
    run_id: UUID
    basis: PnlBasis
    trades: list[Trade]
    metrics: list[MetricResult]
    findings: list[Finding]
    not_evaluated: list[str]
    regimes: dict[UUID, RegimeResult]
    warnings: list[str]
    provenance: list[MarketDataResult] = field(default_factory=list)


@dataclass(slots=True)
class TradeAnalysis:
    """The results of one trade, for display. They are not stored."""
    trade: Trade
    basis: PnlBasis
    metrics: dict[str, MetricResult]
    regime: RegimeResult | None
    findings: list[Finding]
    bars: list[Bar]                             # One-minute prices around the fills. Empty when the provider does not allow them on screen
    sources: list[MarketDataResult]
    warnings: list[str]


class RunAnalysis:
    def __init__(self, db: Database, router: MarketDataRouter, clock: SessionClock, defaults: AnalysisConfig):
        self._db, self._router, self._clock, self.defaults = db, router, clock, defaults

    def execute(self, session_id: UUID, import_ids: Sequence[UUID] | None = None, *, filters: AnalysisFilter | None = None,
                overrides: dict[str, dict] | None = None, starting_equity: Decimal | None = None) -> AnalysisResult:
        config, filters = self.defaults.override(overrides), filters or AnalysisFilter()
        clock = SessionClock(config.session)
        started, run_id = datetime.now(UTC), uuid4()
        with self._db.session() as s:
            if import_ids is None:
                import_ids = [i.import_id for i in repo.list_imports(s, session_id)]
            executions = repo.load_executions(s, session_id, import_ids)
        if not executions:
            raise AppError("There are no executions to analyse. Import trades first.", "NO_DATA")

        # Trades are built from every selected fill before filtering, so a filter never cuts a position in half.
        built = build_trades(clock.stamp(e) for e in executions)
        trades = [x for x in built.trades if filters.accepts(x)]
        warnings = self._build_warnings([] if filters.trades else built.unmatched_sells, trades)
        basis = m.choose_basis(trades)
        if basis is PnlBasis.GROSS:
            warnings.append("MISSING_FEES: At least one trade has unknown fees, so this run uses gross P&L throughout.")

        used: dict[UUID, MarketDataResult] = {}
        regimes = self._regimes(trades, config, warnings, used)
        minute_bars = self._minute_bars(trades, config, warnings, used)
        quality = {x.trade_id: assess_trade(x, minute_bars.get(x.symbol), clock, config) for x in trades}

        results = m.outcome_metrics(trades, basis, config.sample, starting_equity)
        results += self._quality_metrics([x for x in trades if x.status is TradeStatus.CLOSED], quality, config)
        for name, key in GROUPS.items():
            results += m.grouped_metrics(trades, basis, config.sample, name, key)
        results += m.grouped_metrics(trades, basis, config.sample, "regime",
                                     lambda x: regimes[x.trade_id].label.value if x.trade_id in regimes else Regime.UNAVAILABLE.value)
        results += m.grouped_metrics(trades, basis, config.sample, "strategy_regime", lambda x: None if x.strategy_id is None else
                                     f"{x.strategy_id} / {regimes[x.trade_id].label.value if x.trade_id in regimes else Regime.UNAVAILABLE.value}")
        results += self._alignment(trades, regimes)
        findings, not_evaluated = evaluate(FindingContext(trades, basis, config, clock, regimes, minute_bars))
        if not_evaluated:
            warnings.append("NOT_EVALUATED: These rules have no limit set: " + ", ".join(x.split(".")[1] for x in not_evaluated) + ".")

        per_trade = [r for x in trades for r in self._trade_metrics(x, quality[x.trade_id], basis)]
        result = AnalysisResult(run_id, basis, trades, results, findings, not_evaluated, regimes, warnings, list(used.values()))
        parameters = {"config": config.model_dump(mode="json"), "filters": repo.jsonable(filters.as_dict()), "basis": basis.value,
                      "starting_equity": repo.jsonable(starting_equity), "not_evaluated": not_evaluated,
                      "market_data": [str(k) for k in used if k]}
        self._save(result, session_id, list(import_ids), parameters, started, per_trade)
        return result

    def one_symbol(self, session_id: UUID, run_id: UUID, symbol: str, group_by: str | None = None, start: date | None = None,
                   end: date | None = None) -> tuple[list[Trade], list[MetricResult]]:
        """The closed trades of a saved run in one symbol and their results, from the same fills, filters, settings, and formulas.
        Nothing is saved, and no market data is needed, so there is no slippage, timing, or market trend."""
        with self._db.session() as s:
            run = repo.get_run(s, run_id, session_id)
            stored, executions = run.parameters, repo.load_executions(s, session_id, list(run.import_ids))
        config, saved = self.defaults.override(stored["config"]), AnalysisFilter.from_dict(stored["filters"])
        clock, wanted = SessionClock(config.session), replace(saved, start=start or saved.start, end=end or saved.end)
        trades = [x for x in build_trades(clock.stamp(e) for e in executions).trades
                  if x.symbol == symbol and x.status is TradeStatus.CLOSED and wanted.accepts(x)]
        basis = PnlBasis(stored["basis"])
        if group_by:
            return trades, m.grouped_metrics(trades, basis, config.sample, group_by, GROUPS[group_by])
        return trades, m.outcome_metrics(trades, basis, config.sample)

    def one_trade(self, trade: Trade) -> TradeAnalysis:
        """What a run says about this trade, from the same formulas and default settings. Nothing is saved. Rules that compare trades with each
        other, for example unusual results, need a run."""
        config, warnings, used = self.defaults, [], {}
        regimes = self._regimes([trade], config, warnings, used)
        series = self._minute_bars([trade], config, warnings, used)
        bars, basis = series.get(trade.symbol), m.choose_basis([trade])
        metrics = self._trade_metrics(trade, assess_trade(trade, bars, self._clock, config), basis)
        findings, _ = evaluate(FindingContext([trade], basis, config, self._clock, regimes, series))
        shown = bars is not None and all(x.display_allowed for x in used.values() if x.interval is Interval.MINUTE)
        return TradeAnalysis(trade, basis, {x.metric_name: x for x in metrics}, regimes.get(trade.trade_id), findings, bars.bars if shown else [],
                             list(used.values()), warnings)

    # ---- inputs
    @staticmethod
    def _build_warnings(unmatched_sells: list[Fill], trades: list[Trade]) -> list[str]:
        warnings = []
        if unmatched_sells:
            symbols = ", ".join(sorted({f.execution.symbol for f in unmatched_sells}))
            warnings.append(f"UNMATCHED_SELL: {len(unmatched_sells)} sells have no open position in the data ({symbols}) and are left out.")
        still_open = sum(x.status is TradeStatus.OPEN for x in trades)
        if still_open:
            warnings.append(f"OPEN_TRADES: {still_open} open trades are listed but are not part of the results.")
        return warnings

    def _regimes(self, trades, config, warnings, used) -> dict[UUID, RegimeResult]:
        by_symbol: dict[str, list[Trade]] = defaultdict(list)
        for x in trades:
            by_symbol[x.symbol].append(x)
        out: dict[UUID, RegimeResult] = {}
        for symbol, group in by_symbol.items():
            days = sorted({x.entry_trade_date for x in group})
            try:
                data = self._router.daily_history(symbol, days[0], days[-1], config.regime.lookback)
            except DataUnavailable as exc:
                warnings.append(f"{exc.code}: {exc.message}. Regimes are unavailable. " + "; ".join(exc.reasons))
                continue
            used[data.reference_id] = data
            bars = [DailyBar(b.start.date(), b.open, b.high, b.low, b.close, b.volume) for b in data.bars]
            labels = {d: classify_regime(symbol, d, bars, config.regime, config.volatility, data.adjustment_mode == "splits") for d in days}
            missing = [r for r in labels.values() if r.label is Regime.UNAVAILABLE]
            if missing:
                warnings.append(f"REGIME_UNAVAILABLE: {symbol} on {len(missing)} of {len(labels)} dates. {missing[0].reason}")
            out |= {x.trade_id: labels[x.entry_trade_date] for x in group}
        return out

    def _minute_bars(self, trades, config, warnings, used) -> dict[str, BarSeries]:
        """Bars for every date with a fill. Only the part around that day's fills is loaded, which is all the measures use."""
        margin = timedelta(minutes=1 + max(config.timing.window_minutes, config.slippage.max_reference_age_minutes + 1,
                                           config.findings.premature_exit_minutes))
        needed: dict[str, dict[date, list[datetime]]] = defaultdict(lambda: defaultdict(list))
        fills = [f.execution for x in trades for f in x.entries + x.exits]
        for e in fills:
            needed[e.symbol][e.trade_date].append(e.executed_at)
        for e in fills:                                     # An order can be older than its fill, even by days
            if e.order_time and (day := self._clock.classify(e.order_time)[0]) in needed[e.symbol]:
                needed[e.symbol][day].append(e.order_time)
        series = {}
        for symbol, days in needed.items():
            bars, failed, reason = [], 0, ""
            for day in sorted(days):
                try:
                    data = self._router.minute_day(symbol, day, (min(days[day]) - margin, max(days[day]) + margin))
                    used[data.reference_id] = data
                    bars += data.bars
                except DataUnavailable as exc:
                    failed, reason = failed + 1, "; ".join(exc.reasons)
            if failed:
                warnings.append(f"DATA_UNAVAILABLE: No one-minute bars for {symbol} on {failed} of {len(days)} dates. {reason}")
            if bars:
                series[symbol] = BarSeries(bars)
        return series

    # ---- results
    @staticmethod
    def _quality_metrics(closed: list[Trade], quality: dict[UUID, TradeQuality], config: AnalysisConfig) -> list[MetricResult]:
        """Averages over the trades where the measure exists, with that count as the sample size. Slippage is weighted by value."""
        out = []
        measures = {name: [(x, getattr(quality[x.trade_id], attr)) for x in closed] for name, (attr, _, _) in QUALITY.items()}
        measures["planned_risk_reward"] = [(x, planned_risk_reward(x)) for x in closed]
        groups = [(None, None, lambda x: True)] + [
            (g, v, lambda x, g=g, v=v: GROUPS[g](x) == v) for g in ("broker", "strategy", "session", "execution_type")
            for v in sorted({GROUPS[g](x) for x in closed} - {None})]
        for name, pairs in measures.items():
            unit, benchmark = QUALITY[name][1:] if name in QUALITY else ("ratio", None)
            for group_by, group_value, belongs in groups:
                chosen = [(x, q.value) for x, q in pairs if q.value is not None and belongs(x)]
                weights = [x.quantity * x.avg_entry if unit == "bps" else Decimal(1) for x, _ in chosen]
                value = sum((v * w for (_, v), w in zip(chosen, weights)), Decimal(0)) / sum(weights) if chosen else None
                flags = ({m.LOW_SAMPLE} if len(chosen) < config.sample.low_warning else set()) | {w for x, q in pairs if q.value is not None and belongs(x) for w in q.warnings}
                if chosen and len(chosen) < sum(belongs(x) for x in closed):
                    flags.add("PARTIAL_COVERAGE")
                out.append(MetricResult(name, value, unit, len(chosen), MetricStatus.UNAVAILABLE if value is None else MetricStatus.OK,
                                        benchmark=benchmark, group_by=group_by, group_value=group_value, warnings=tuple(sorted(flags))))
        return out

    @staticmethod
    def _alignment(trades: list[Trade], regimes: dict[UUID, RegimeResult]) -> list[MetricResult]:
        counts = alignment_summary(trades, regimes)
        out = [MetricResult(f"regime_{k}_count", Decimal(v), "count", len(trades)) for k, v in counts.items()]
        judged = counts["aligned"] + counts["counter_regime"]
        rate = Decimal(counts["aligned"] * 100) / judged if judged else None
        out.append(MetricResult("regime_alignment_rate", rate, "%", judged, MetricStatus.OK if judged else MetricStatus.UNAVAILABLE))
        return out

    @staticmethod
    def _trade_metrics(x: Trade, q: TradeQuality, basis: PnlBasis) -> list[MetricResult]:
        def make(name: str, measure: Measure, unit: str, benchmark: str | None = None) -> MetricResult:
            ok = measure.value is not None
            return MetricResult(name, measure.value, unit, int(ok), MetricStatus.OK if ok else MetricStatus.UNAVAILABLE, benchmark=benchmark,
                                trade_id=x.trade_id, warnings=measure.warnings if ok else (measure.reason,))
        return [make(name, getattr(q, attr), unit, bench) for name, (attr, unit, bench) in QUALITY.items()] + [
            make("planned_risk_reward", planned_risk_reward(x), "ratio")]

    # ---- storage
    def _save(self, r: AnalysisResult, session_id, import_ids, parameters, started, per_trade) -> None:
        with self._db.session() as s:
            s.add(t.AnalysisRun(run_id=r.run_id, session_id=session_id, run_type=RunType.TRADE_ANALYSIS.value, import_ids=import_ids,
                                parameters=parameters, formula_version=FORMULA_VERSION, status="COMPLETED", warnings=r.warnings,
                                started_at=started, finished_at=datetime.now(UTC)))
            s.flush()
            daily_ref = {p.symbol: p.reference_id for p in r.provenance if p.interval.value == "1d"}
            regime_ids = self._save_regimes(s, r, daily_ref)
            if r.trades:
                repo.bulk_insert(s, t.TradeRow, [{
                    "trade_id": x.trade_id, "run_id": r.run_id, "regime_id": regime_ids.get((x.symbol, x.entry_trade_date)), "symbol": x.symbol,
                    "direction": x.direction.value, "quantity": x.quantity, "entry_at": x.entry_at, "exit_at": x.exit_at,
                    "exit_trade_date": x.exit_trade_date, "avg_entry": x.avg_entry, "avg_exit": x.avg_exit, "gross_pnl": x.gross_pnl,
                    "fees": x.fees, "net_pnl": x.net_pnl, "entry_bucket": x.entry_bucket.value if x.entry_bucket else None, "broker": x.broker,
                    "strategy_id": x.strategy_id, "execution_type": x.execution_type.value, "status": x.status.value} for x in r.trades])
                repo.bulk_insert(s, t.TradeExecution, [
                    {"trade_id": x.trade_id, "execution_id": f.execution.execution_id, "role": role, "quantity": f.quantity}
                    for x in r.trades for role, fills in (("ENTRY", x.entries), ("EXIT", x.exits)) for f in fills])
            repo.bulk_insert(s, t.ExecutionMetric, [{
                "run_id": r.run_id, "trade_id": k.trade_id, "metric_name": k.metric_name, "group_by": k.group_by, "group_value": k.group_value,
                "value": k.value, "unit": k.unit, "status": k.status.value, "basis": k.basis.value if k.basis else None,
                "sample_size": k.sample_size, "benchmark": k.benchmark, "warnings": list(k.warnings)} for k in r.metrics + per_trade])
            if r.findings:
                repo.bulk_insert(s, t.StrategyAudit, [{
                    "run_id": r.run_id, "trade_id": f.trade_ids[0] if len(f.trade_ids) == 1 else None, "strategy_id": f.strategy_id,
                    "finding_type": f.finding_type.value, "severity": f.severity.value, "message": f.message,
                    "evidence": repo.jsonable({**f.evidence, "trade_ids": list(f.trade_ids)}),
                    "rule_parameters": repo.jsonable(f.rule_parameters)} for f in r.findings])

    @staticmethod
    def _save_regimes(s, r: AnalysisResult, daily_ref) -> dict[tuple, UUID]:
        k, wanted = t.MarketRegime, {(v.symbol, v.trade_date): v for v in r.regimes.values()}
        if not wanted:
            return {}
        stored = {(x.symbol, x.trade_date, x.method_version, x.reference_id): x for x in s.scalars(select(k).where(
            k.symbol.in_({symbol for symbol, _ in wanted}), k.trade_date.in_({day for _, day in wanted})))}
        ids: dict[tuple, UUID] = {}
        new = []
        for key, x in wanted.items():
            values = {"label": x.label.value, "sma_fast": x.sma_fast, "sma_slow": x.sma_slow, "rsi": x.rsi, "volatility_score": x.volatility_score,
                      "volatility_state": x.volatility_state.value}
            ref = daily_ref.get(x.symbol)
            old = stored.get((*key, x.method_version, ref))
            if old is not None and all(getattr(old, name) == v for name, v in values.items()):
                ids[key] = old.regime_id
                continue
            # Different indicator settings on the same data are a different method.
            ids[key] = uuid4()
            new.append({"regime_id": ids[key], "reference_id": ref, "symbol": x.symbol, "trade_date": x.trade_date, "reason": x.reason,
                        "method_version": x.method_version if old is None else f"{x.method_version}+{r.run_id}", **values})
        repo.bulk_insert(s, k, new)
        return ids


__all__ = ["AnalysisFilter", "AnalysisResult", "RunAnalysis", "TradeAnalysis"]
