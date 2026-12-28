"""The six assistant tools. The session and run come from the application; the model supplies only the arguments below."""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from trade_performer.application.errors import AppError, DataUnavailable
from trade_performer.application.use_cases.compare_event import CompareHistoricalEvent
from trade_performer.application.use_cases.research import RESEARCH_TYPES, STRATEGY_TYPES, Research
from trade_performer.application.use_cases.run_analysis import GROUPS, AnalysisFilter, RunAnalysis
from trade_performer.domain.models import MetricResult
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database

from ..state import ToolResult

log = logging.getLogger(__name__)
GroupBy = Literal["broker", "strategy", "execution_type", "session", "peak_hour", "direction", "symbol", "regime", "strategy_regime"]
CORE_METRICS = ("trade_count", "win_count", "loss_count", "total_pnl", "win_rate", "average_win", "average_loss", "payoff_ratio",
                "expectancy_per_trade", "max_drawdown", "arrival_slippage_bps", "efficiency_score")
SYMBOL = r"^[A-Z]{1,6}(\.[A-Z]{1,3})?$"


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PeriodArgs(_Args):
    start_date: date | None = Field(None, description="First exit date to include, YYYY-MM-DD. Leave out for the whole run.")
    end_date: date | None = Field(None, description="Last exit date to include, YYYY-MM-DD.")
    group_by: GroupBy | None = Field(None, description="Split the results by this attribute.")


class EfficiencyArgs(PeriodArgs):
    """Calculated trading results for the user's trades: P&L, win rate, expectancy, drawdown, slippage, timing, efficiency, findings."""
    symbol: str | None = Field(None, pattern=SYMBOL, description="Only the trades in this symbol. Can be combined with group_by, for example peak_hour.")
    metric_names: list[str] | None = Field(None, description="Only these metrics. Leave out for the main ones.")
    include_findings: bool = Field(False, description="Also return rule findings, such as low risk/reward or unusual results.")


class RegimeArgs(PeriodArgs):
    """How the user's trades lined up with the daily market trend (bullish, bearish, neutral, or unavailable)."""


class MarketArgs(_Args):
    """Market prices for one US-listed equity, summarised, with the data source."""
    symbol: str = Field(pattern=SYMBOL)
    request_type: Literal["daily", "latest"] = "daily"
    start_date: date | None = None
    end_date: date | None = None


class StrategyArgs(_Args):
    """Search the user's own trading rules, risk guidelines, and strategy specifications."""
    query: str = Field(min_length=3, max_length=400)


class ResearchArgs(_Args):
    """Search the approved research papers. Returns passages with citations."""
    query: str = Field(min_length=3, max_length=400)
    published_from: date | None = None
    published_to: date | None = None
    publication: str | None = None


class EventArgs(_Args):
    """Compare market conditions in a past event with those in the user's analysis period, for one symbol."""
    event_name: str
    symbol: str = Field(pattern=SYMBOL)


def _metric(row: t.ExecutionMetric | MetricResult) -> dict:
    places = {"USD": 2, "%": 2, "count": 0, "ratio": 4}.get(row.unit, 2)
    out = {"metric_name": row.metric_name, "value": None if row.value is None else f"{row.value:.{places}f}", "unit": row.unit,
           "status": row.status, "sample_size": row.sample_size, "warnings": row.warnings}
    if row.group_value is not None:
        out["group"] = {row.group_by: row.group_value}
    if row.basis:
        out["basis"] = row.basis
    return out


class Toolbox:
    def __init__(self, db: Database, analysis: RunAnalysis, router: MarketDataRouter, research: Research, events: CompareHistoricalEvent):
        self._db, self._analysis, self._router, self._research, self._events = db, analysis, router, research, events
        self._tools: dict[str, tuple[type[_Args], Callable[[_Args, UUID, UUID | None], tuple[object, list[dict]]]]] = {
            "trade_efficiency_calculator": (EfficiencyArgs, self._efficiency),
            "regime_alignment_checker": (RegimeArgs, self._regime),
            "market_data_retriever": (MarketArgs, self._market),
            "strategy_knowledge_search": (StrategyArgs, lambda a, *_: self._search(a.query, STRATEGY_TYPES)),
            "financial_research_search": (ResearchArgs, lambda a, *_: self._search(
                a.query, RESEARCH_TYPES, published_from=a.published_from, published_to=a.published_to, publication=a.publication)),
            "historical_event_comparator": (EventArgs, self._event),
        }

    def schemas(self) -> list[dict]:
        """Tool descriptions for the model. The event tool is offered only while its feature flag is on."""
        out = []
        for name, (args, _) in self._tools.items():
            if name == "historical_event_comparator" and not self._events.enabled():
                continue
            schema = args.model_json_schema()
            out.append({"type": "function", "function": {"name": name, "description": args.__doc__.strip(), "parameters": schema}})
        return out

    def run(self, name: str, arguments: dict, session_id: UUID, run_id: UUID | None) -> ToolResult:
        """Validate, execute, and turn any failure into an error result. At most two attempts, and only for unexpected faults."""
        if name not in self._tools:
            return ToolResult(name, arguments, False, error_code="UNKNOWN_TOOL", error="There is no such tool.")
        model, handler = self._tools[name]
        try:
            args = model.model_validate(arguments)
        except ValidationError as exc:
            detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            return ToolResult(name, arguments, False, error_code="INVALID_ARGUMENTS", error=detail)
        clean = args.model_dump(mode="json", exclude_none=True)
        for attempt in (1, 2):
            try:
                data, citations = handler(args, session_id, run_id)
                return ToolResult(name, clean, True, repo.jsonable(data), citations=citations)
            except AppError as exc:
                reasons = "; ".join(exc.reasons) if isinstance(exc, DataUnavailable) else ""
                return ToolResult(name, clean, False, error_code=exc.code, error=f"{exc.message} {reasons}".strip())
            except Exception:
                log.exception("Tool %s failed (attempt %d)", name, attempt)
        return ToolResult(name, clean, False, error_code="TOOL_FAILED", error="The tool stopped unexpectedly.")

    # ---- user results
    def _run_for(self, args: PeriodArgs, session_id: UUID, run_id: UUID | None) -> UUID:
        """The active run, or a new run by the same engine when the question asks for a different period."""
        if run_id is None:
            raise AppError("No analysis run is selected. Run an analysis first.", "NO_RUN")
        with self._db.session() as s:
            run = repo.get_run(s, run_id, session_id)
            stored, import_ids = run.parameters, list(run.import_ids)
        old = stored["filters"]
        start, end = args.start_date or old.get("start"), args.end_date or old.get("end")
        if str(start) == str(old.get("start")) and str(end) == str(old.get("end")):
            return run_id
        filters = AnalysisFilter.from_dict({**old, "start": start, "end": end})
        return self._analysis.execute(session_id, import_ids, filters=filters, overrides=stored["config"]).run_id

    def _metrics(self, session_id: UUID, run_id: UUID, names: tuple[str, ...], group_by: str | None) -> dict:
        m = t.ExecutionMetric
        with self._db.session() as s:
            run = repo.get_run(s, run_id, session_id)
            q = select(m).where(m.run_id == run_id, m.trade_id.is_(None), m.metric_name.in_(names))
            rows = s.scalars(q.where(m.group_by == group_by) if group_by else q.where(m.group_by.is_(None))).all()
            dates = s.scalars(select(t.TradeRow.exit_trade_date).where(t.TradeRow.run_id == run_id, t.TradeRow.exit_trade_date.is_not(None))).all()
            return self._table(run, dates, rows, names)

    @staticmethod
    def _table(run: t.AnalysisRun, dates: list[date], rows: list, names: tuple[str, ...]) -> dict:
        return {"period": {"start": min(dates, default=None), "end": max(dates, default=None)}, "formula_version": run.formula_version,
                "basis": run.parameters["basis"],
                "metrics": [_metric(r) for r in sorted(rows, key=lambda r: (r.group_value or "", names.index(r.metric_name)))],
                "run_warnings": run.warnings}

    def _one_symbol(self, a: EfficiencyArgs, session_id: UUID, run_id: UUID | None) -> dict:
        if run_id is None:
            raise AppError("No analysis run is selected. Run an analysis first.", "NO_RUN")
        if a.group_by and a.group_by not in GROUPS:
            raise AppError("The split by market trend is not available for one symbol. Leave out symbol or choose another split.", "INVALID_ARGUMENTS")
        trades, results = self._analysis.one_symbol(session_id, run_id, a.symbol, a.group_by, a.start_date, a.end_date)
        if not trades:
            raise AppError(f"This analysis has no closed trades in {a.symbol} for the period.", "NO_DATA")
        names = tuple(a.metric_names or CORE_METRICS)
        with self._db.session() as s:
            run = repo.get_run(s, run_id, session_id)
            data = self._table(run, [x.exit_trade_date for x in trades], [r for r in results if r.metric_name in names], names)
        return {"symbol": a.symbol, **data, "note": "Slippage, timing, and efficiency scores are not calculated for one symbol."}

    def _efficiency(self, a: EfficiencyArgs, session_id, run_id):
        if a.symbol:
            data = self._one_symbol(a, session_id, run_id)
        else:
            run_id = self._run_for(a, session_id, run_id)
            data = self._metrics(session_id, run_id, tuple(a.metric_names or CORE_METRICS), a.group_by)
        if a.group_by in ("peak_hour", "session"):
            with self._db.session() as s:
                stored = repo.get_run(s, run_id, session_id).parameters["config"]
            clock, last = SessionClock(self._analysis.defaults.override(stored).session), data["period"]["end"] or datetime.now(UTC).date()
            data["peak_hours"] = clock.peak_hours(last.year)
        if a.group_by:
            minimum = self._analysis.defaults.sample.min_group
            small = sorted({next(iter(x["group"].values())) for x in data["metrics"] if x["metric_name"] == "trade_count" and x["sample_size"] < minimum})
            if small:
                data["not_comparable"] = {"groups": small, "reason": f"Fewer than {minimum} closed trades"}
        if a.include_findings:
            with self._db.session() as s:
                q = select(t.StrategyAudit).where(t.StrategyAudit.run_id == run_id)
                if a.symbol:
                    q = q.join(t.TradeRow, t.TradeRow.trade_id == t.StrategyAudit.trade_id).where(
                        t.TradeRow.symbol == a.symbol, t.TradeRow.exit_trade_date.between(data["period"]["start"], data["period"]["end"]))
                rows = s.scalars(q).all()
                counts: dict[str, int] = {}
                for r in rows:
                    counts[r.finding_type] = counts.get(r.finding_type, 0) + 1
                data["finding_counts"] = counts
                data["finding_examples"] = [{"type": r.finding_type, "message": r.message} for r in rows][:12]
        return data, []

    def _regime(self, a: RegimeArgs, session_id, run_id):
        run_id = self._run_for(a, session_id, run_id)
        names = ("regime_alignment_rate", "regime_aligned_count", "regime_counter_regime_count", "regime_neutral_count", "regime_unavailable_count")
        data = self._metrics(session_id, run_id, names, None)
        by_regime = self._metrics(session_id, run_id, ("trade_count", "win_rate", "expectancy_per_trade", "total_pnl"), "regime")
        data["results_by_regime"] = by_regime["metrics"]
        data["note"] = "The rate counts only trades with a bullish or bearish trend. A counter-trend trade is not necessarily a poor trade."
        return data, []

    # ---- market data
    def _market(self, a: MarketArgs, *_):
        if a.request_type == "latest":
            p = self._router.latest(a.symbol)
            return {"symbol": p.symbol, "price": p.price, "at": p.at, "provider": p.provider, "coverage": p.coverage_label}, []
        end = a.end_date or datetime.now(UTC).date() - timedelta(days=1)
        start = a.start_date or end - timedelta(days=30)
        if start > end:
            raise AppError("The start date is after the end date.", "INVALID_ARGUMENTS")
        r = self._router.daily_range(a.symbol, start, end)
        data = {"symbol": r.symbol, "provider": r.provider, "dataset": r.dataset, "coverage": r.coverage_label, "adjustment": r.adjustment_mode,
                "first_day": r.bars[0].start.date(), "last_day": r.bars[-1].start.date(), "daily_bars": len(r.bars), "warnings": r.warnings,
                "display_allowed": r.display_allowed}
        if r.display_allowed:
            first, last = r.bars[0], r.bars[-1]
            data |= {"first_open": first.open, "last_close": last.close, "highest": max(b.high for b in r.bars), "lowest": min(b.low for b in r.bars),
                     "change_percent": f"{(last.close / first.open - 1) * 100:.2f}"}
        else:
            data["note"] = "This provider's prices may be used in calculations but not shown."
        return data, []

    # ---- documents
    def _search(self, query: str, doc_types, **filters):
        found = self._research.search(query, doc_types, **filters)
        if not found:
            raise AppError("The knowledge base has nothing on this topic.", "NO_EVIDENCE")
        citations = [{"id": None, "chunk_id": str(e.chunk_id), "citation": e.citation, "reference": e.reference, "source": e.source_uri, "similarity": round(e.similarity, 3)}
                     for e in found]
        return [{"source_id": None, "title": e.title, "year": e.year, "section": e.section, "text": e.text} for e in found], citations

    def _event(self, a: EventArgs, session_id, run_id):
        if run_id is None:
            raise AppError("No analysis run is selected. Run an analysis first.", "NO_RUN")
        return self._events.by_name(a.event_name, a.symbol, session_id, run_id).as_dict(), []
