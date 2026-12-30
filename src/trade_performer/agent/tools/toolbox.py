"""The seven assistant tools. The session and run come from the application; the model supplies only the arguments below."""
from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from inspect import cleandoc
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError
from sqlalchemy import select

from trade_performer.application.errors import AppError, DataUnavailable
from trade_performer.application.use_cases.compare_event import CompareHistoricalEvent
from trade_performer.application.use_cases.research import RESEARCH_TYPES, STRATEGY_TYPES, Research
from trade_performer.application.use_cases.run_analysis import GROUPS, AnalysisFilter, RunAnalysis
from trade_performer.domain.enums import ExecutionState, MarketSession
from trade_performer.domain.models import MetricResult, Trade
from trade_performer.domain.services.order_cost import OrderCostModel
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.domain.services.trade_builder import open_position
from trade_performer.domain.symbols import canonical_symbol
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database

from ..state import ToolResult
from .order_cost_tool import ZONE, OrderCostArgs, bps, estimate_order, number_of_shares, price, usd

log = logging.getLogger(__name__)
GroupBy = Literal["broker", "strategy", "execution_type", "session", "peak_hour", "direction", "symbol", "regime", "strategy_regime"]
# Slippage can only be judged beside the usual cost of the same orders, and a win rate beside the size of the wins and losses, so these always come together
SLIPPAGE = ("arrival_slippage_bps", "expected_cost_bps", "slippage_range_bps", "excess_slippage_bps", "excess_cost_usd")
OUTCOMES = ("trade_count", "win_count", "loss_count", "total_pnl", "win_rate", "average_win", "average_loss", "payoff_ratio", "expectancy_per_trade")
CORE_METRICS = (*OUTCOMES, "max_drawdown", *SLIPPAGE, "efficiency_score")
SCORES = ("efficiency_score", "entry_timing_score", "exit_timing_score")
FEW_TRADES = 5                                  # At most this many trades in one symbol are described one by one
CHANCE, CHANCE_LIMIT = "group_difference_chance", 5             # Stored for a whole split, so with `group_by` but without a group. The limit is in percent
VERDICTS = ("WITHIN_NORMAL", "ABOVE_NORMAL", "BELOW_NORMAL")
# Warnings of the slippage figures in words. The result explains only those that occur
CODES = {
    "NEW_STOCK": "some of these stocks have few daily prices from before the trade, for example because they were listed recently, so their usual cost is less certain.",
    "LARGE_ORDER": "some orders are very large compared with those in the broker reports, in USD or as a share of the daily trading volume, so their expected cost is "
                   "uncertain. If such an order was split over the day, its first parts can have moved the price for the later ones. The reports do not show this, so "
                   "the usual cost can be higher.",
    "OTHER_PERIOD": "some trades are more than six months before or after the months of the broker reports, and costs change over time.",
    "ALGO_ORDER": "an algorithmic order is compared with one market order of the full size, sent at once.",
    "FIXED_SCALE": "no normal range is known for some orders, so their slippage score uses a fixed scale."}
# Up to two endings: BRK.B, NE.WS.A. Other notations, such as brk/b, are changed into this one before the check
Symbol = Annotated[str, Field(pattern=r"^[A-Z]{1,6}(\.[A-Z]{1,3}){0,2}$"), BeforeValidator(lambda x: canonical_symbol(x) if isinstance(x, str) else x)]


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PeriodArgs(_Args):
    start_date: date | None = Field(None, description="First exit date to include, YYYY-MM-DD. Leave out for the whole run.")
    end_date: date | None = Field(None, description="Last exit date to include, YYYY-MM-DD.")
    group_by: GroupBy | None = Field(None, description="Split the results by this attribute.")


class EfficiencyArgs(PeriodArgs):
    """Calculated trading results for the user's trades: P&L, win rate, expectancy, drawdown, slippage, timing, efficiency, findings."""
    symbol: Symbol | None = Field(None, description="Only the trades in this symbol. A few trades are described one by one, with prices, times, and slippage. "
                                  "Can be combined with group_by, for example peak_hour.")
    metric_names: list[str] | None = Field(None, description="Only these metrics. Leave out for the main ones.")
    include_findings: bool = Field(False, description="Also return rule findings, such as low risk/reward or unusual results.")


class RegimeArgs(PeriodArgs):
    """How the user's trades lined up with the daily market trend (bullish, bearish, neutral, or unavailable)."""


class MarketArgs(_Args):
    """Market prices for one US-listed equity, summarised, with the data source."""
    symbol: Symbol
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
    symbol: Symbol


def _metric(row: t.ExecutionMetric | MetricResult) -> dict:
    places = {"USD": 2, "%": 2, "count": 0, "ratio": 4}.get(row.unit, 2)
    out = {"metric_name": row.metric_name, "value": None if row.value is None else f"{row.value:.{places}f}", "unit": row.unit,
           "status": row.status, "sample_size": row.sample_size, "warnings": row.warnings}
    if row.group_value is not None:
        out["group"] = {row.group_by: row.group_value}
    if row.basis:
        out["basis"] = row.basis
    return out


def _names(args: EfficiencyArgs) -> tuple[str, ...]:
    """In a split every figure is repeated for each group, so there the outcomes are only those asked for."""
    names = args.metric_names or CORE_METRICS
    together = (SLIPPAGE,) if args.group_by else (OUTCOMES, SLIPPAGE)
    return tuple(dict.fromkeys((*names, *(x for group in together if not set(names).isdisjoint(group) for x in group))))


def _against_normal(figures: dict[str, Decimal]) -> dict | None:
    """Slippage beside its normal range, so that no answer has to calculate the limits. The stored figures cover the same trades, so together they give
    the slippage of exactly these trades."""
    cost, half, excess = (figures.get(k) for k in SLIPPAGE[1:4])
    if cost is None or half is None or excess is None:
        return None
    return {"slippage_bps": bps(cost + excess), "expected_cost_bps": bps(cost), "normal_from_bps": bps(cost - half), "normal_to_bps": bps(cost + half)}


def _judged(measures: dict[str, t.ExecutionMetric]) -> dict | None:
    """The slippage of one trade beside its normal range. None without an expected cost."""
    if (compared := _against_normal({name: r.value for name, r in measures.items()})) is None:
        return None
    return {"verdict": next(w for w in measures["excess_slippage_bps"].warnings if w in VERDICTS), **compared, "excess_cost_usd": usd(measures["excess_cost_usd"].value)}


def _reference(rows: Sequence[t.ExecutionMetric]) -> str:
    """What the slippage is compared with, in words that an answer can use."""
    costs, codes = [r for r in rows if r.metric_name == "expected_cost_bps"], {w for r in rows for w in r.warnings}
    known = next((r for r in costs if r.value is not None), None)
    if not costs:
        return "This run was calculated before the app knew expected costs. Run the analysis again to see them."
    if known is None:
        return ("No expected cost is available. It needs the order time, the daily and one-minute prices of the stock with their trading volume, and orders in "
                "regular trading hours that did not wait for their price: market orders, limit orders that could be filled at once, or algorithmic orders.")
    return " ".join((
        f"expected_cost_bps is what orders like these usually cost. It is calculated from the price, the trading volume, and the daily range of each stock, and "
        f"learned from {known.benchmark}: brokers for private investors, regular trading hours only. The normal range, from normal_from_bps to normal_to_bps, is "
        "where 9 of 10 ordinary fills lie: the price also moves until an order is filled, and the expected cost is itself an estimate. WITHIN_NORMAL, "
        "ABOVE_NORMAL (more expensive), and BELOW_NORMAL (better) compare slippage_bps with this range.", *(f"{code}: {text}" for code, text in CODES.items() if code in codes)))


def _chance(row: t.ExecutionMetric | MetricResult | None) -> dict:
    """Whether random groups of the same trades would differ as much as the groups of a split."""
    if row is None or row.value is None:
        return {"chance_percent": None, "reading": "It is not known whether the groups differ more than chance explains. This needs two groups with enough "
                "closed trades, and a run that was calculated with the current version."}
    percent = round(row.value, 1)                       # Judged as it is shown, so that figure and words always agree
    return {"chance_percent": str(percent) if percent else "below 0.1", "trades": row.sample_size,
            "reading": "The difference in average P&L per trade may be only chance." if percent >= CHANCE_LIMIT else
            "The difference in average P&L per trade is unlikely to be only chance. This does not say why the groups differ.",
            "meaning": "How often the average P&L per trade of these groups would differ at least this much if the same trades were dealt out to them at random. "
                       f"From {CHANCE_LIMIT}% on, the difference may be only chance. It says nothing about slippage or scores."}


class Toolbox:
    def __init__(self, db: Database, analysis: RunAnalysis, router: MarketDataRouter, research: Research, events: CompareHistoricalEvent,
                 order_cost: OrderCostModel | None = None):
        self._db, self._analysis, self._router, self._research, self._events, self._costs = db, analysis, router, research, events, order_cost
        self._tools: dict[str, tuple[type[_Args], Callable[[_Args, UUID, UUID | None], tuple[object, list[dict]]]]] = {
            "trade_efficiency_calculator": (EfficiencyArgs, self._efficiency),
            "regime_alignment_checker": (RegimeArgs, self._regime),
            "market_data_retriever": (MarketArgs, self._market),
            "order_cost_estimator": (OrderCostArgs, lambda a, *_: (estimate_order(a, self._costs, self._router), [])),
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
            schema = {k: v for k, v in args.model_json_schema().items() if k != "description"}          # The same text as the description of the tool
            out.append({"type": "function", "function": {"name": name, "description": cleandoc(args.__doc__), "parameters": schema}})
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
            q = select(m).where(m.run_id == run_id, m.trade_id.is_(None), m.metric_name.in_((*names, CHANCE)))
            rows = s.scalars(q.where(m.group_by == group_by) if group_by else q.where(m.group_by.is_(None))).all()
            dates = s.scalars(select(t.TradeRow.exit_trade_date).where(t.TradeRow.run_id == run_id, t.TradeRow.exit_trade_date.is_not(None))).all()
            data = self._table(run, dates, rows, names, group_by)
            if "expected_cost_bps" in names:
                data["slippage_reference"] = _reference(rows)
            return data

    @staticmethod
    def _table(run: t.AnalysisRun, dates: list[date], rows: list, names: tuple[str, ...], group_by: str | None) -> dict:
        """The figure for a whole split is not a result of one of its groups, so it stands beside the list."""
        listed = sorted((r for r in rows if r.metric_name in names and r.metric_name != CHANCE), key=lambda r: (r.group_value or "", names.index(r.metric_name)))
        metrics = [_metric(r) for r in listed]
        for r, out in zip(listed, metrics):
            if r.metric_name == "excess_slippage_bps":
                out |= _against_normal({x.metric_name: x.value for x in listed if x.group_value == r.group_value}) or {}
        data = {"period": {"start": min(dates, default=None), "end": max(dates, default=None)}, "formula_version": run.formula_version,
                "basis": run.parameters["basis"], "metrics": metrics, "run_warnings": run.warnings}
        if group_by:
            data["difference_between_groups"] = _chance(next((r for r in rows if r.metric_name == CHANCE), None))
        return data

    def _new_york(self, moment: datetime) -> str:
        return f"{moment.astimezone(self._router.clock.tz):%Y-%m-%d %H:%M}"

    def _stored_trades(self, run_id: UUID, symbol: str, start: date, end: date) -> list[tuple[t.TradeRow, dict[str, t.ExecutionMetric]]]:
        """The closed trades of a run in one symbol, each with its own measures."""
        m, x, measures = t.ExecutionMetric, t.TradeRow, defaultdict(dict)
        with self._db.session() as s:
            rows = s.scalars(select(x).where(x.run_id == run_id, x.symbol == symbol, x.exit_trade_date.between(start, end)).order_by(x.entry_at)).all()
            for r in s.scalars(select(m).where(m.trade_id.in_([row.trade_id for row in rows]), m.metric_name.in_((*SLIPPAGE, *SCORES)))):
                measures[r.trade_id][r.metric_name] = r
        return [(row, measures[row.trade_id]) for row in rows]

    def _single_trades(self, trades: list[tuple[t.TradeRow, dict[str, t.ExecutionMetric]]]) -> dict:
        """The slippage of each trade in one symbol beside its own normal range. These ranges cannot be merged into one, so the trades are counted."""
        judged = [(row, measures["excess_cost_usd"].value, found) for row, measures in trades if (found := _judged(measures))]
        out = {"trades_with_expected_cost": len(judged), **{name: sum(found["verdict"] == name for _, _, found in judged) for name in VERDICTS},
               "excess_cost_usd": usd(sum((excess for _, excess, _ in judged), Decimal(0))) if judged else None}
        if len(trades) > FEW_TRADES:
            outside = sorted((x for x in judged if x[2]["verdict"] != "WITHIN_NORMAL"), key=lambda x: -abs(x[1]))
            out["largest_outside_normal"] = [{"entry_new_york": self._new_york(row.entry_at), "direction": row.direction, **found} for row, _, found in outside[:FEW_TRADES]]
        return out | {"reference": _reference([r for _, measures in trades for r in measures.values()])}

    def _described(self, row: t.TradeRow, measures: dict[str, t.ExecutionMetric]) -> dict:
        """One closed trade with the facts that the side panel of the blotter shows."""
        def shown(name: str) -> str | None:
            return bps(r.value) if (r := measures.get(name)) and r.value is not None else None
        out = {"direction": row.direction, "shares": number_of_shares(row.quantity), "entry_new_york": self._new_york(row.entry_at),
               "average_entry_price_usd": price(row.avg_entry), "exit_new_york": self._new_york(row.exit_at), "average_exit_price_usd": price(row.avg_exit),
               **{f"{name}_usd": None if value is None else f"{value:.2f}" for name, value in (("gross_pnl", row.gross_pnl), ("fees", row.fees), ("net_pnl", row.net_pnl))},
               "broker": row.broker, "strategy": row.strategy_id, "entered_in_peak_hours": bool(row.entry_bucket) and MarketSession(row.entry_bucket).is_peak}
        out |= _judged(measures) or {"slippage_bps": shown("arrival_slippage_bps"), "expected_cost_bps": shown("expected_cost_bps"), "why_not_compared": " ".join(
            dict.fromkeys(w for name in SLIPPAGE[:2] if (r := measures.get(name)) and r.value is None for w in r.warnings))}
        return out | {name: shown(name) for name in SCORES}

    def _still_open(self, x: Trade) -> dict:
        held = open_position(x)
        return {"direction": x.direction.value, "shares": number_of_shares(x.quantity), "shares_still_open": number_of_shares(held.open_quantity),
                "entry_new_york": self._new_york(x.entry_at), "average_entry_price_usd": price(x.avg_entry),
                "gross_pnl_of_the_closed_part_usd": f"{held.realized_gross:.2f}", "broker": x.broker, "strategy": x.strategy_id}

    def _no_trades(self, session_id: UUID, symbol: str) -> str:
        """Why an analysis has nothing about a symbol. The user may know of trades that are not part of it."""
        e = t.ExecutionRow
        with self._db.session() as s:
            recorded = s.scalar(select(e.execution_id).where(e.session_id == session_id, e.symbol == symbol, e.state == ExecutionState.ACTIVE.value).limit(1))
        return f"This analysis has no trades in {symbol} for the period." + (
            f" The blotter has fills in {symbol}, so they are from another time, were left out of this analysis, or were added after it. A new analysis can include them."
            if recorded else "")

    def _one_symbol(self, a: EfficiencyArgs, session_id: UUID, run_id: UUID | None) -> dict:
        if run_id is None:
            raise AppError("No analysis run is selected. Run an analysis first.", "NO_RUN")
        if a.group_by and a.group_by not in GROUPS:
            raise AppError("The split by market trend is not available for one symbol. Leave out symbol or choose another split.", "INVALID_ARGUMENTS")
        closed, still_open, results = self._analysis.one_symbol(session_id, run_id, a.symbol, a.group_by, a.start_date, a.end_date)
        if not closed and not still_open:
            raise AppError(self._no_trades(session_id, a.symbol), "NO_DATA")
        names, notes = _names(a), ["Averages of slippage, timing, and efficiency are not calculated for one symbol."]
        with self._db.session() as s:
            data = self._table(repo.get_run(s, run_id, session_id), [x.exit_trade_date for x in closed], results, names, a.group_by)
        if closed:
            stored = self._stored_trades(run_id, a.symbol, **data["period"])
            if "expected_cost_bps" in names:
                data["slippage_of_single_trades"] = self._single_trades(stored)
            if len(stored) <= FEW_TRADES:
                data["trades"] = [self._described(*x) for x in stored]
                notes.append("The scores of a trade go from 0 to 100, and 100 is best. Timing says where its price lies between the worst and the best price within 30 "
                             "minutes before and after the fill. It looks back and is not a signal.")
        if still_open:
            data["open_trades"] = [self._still_open(x) for x in still_open]
            notes.append("An open trade has no final result yet and is not part of the figures. It gets one when the whole position is closed.")
        return {"symbol": a.symbol, **data, "note": " ".join(notes)}

    def _efficiency(self, a: EfficiencyArgs, session_id, run_id):
        if a.symbol:
            data = self._one_symbol(a, session_id, run_id)
        else:
            run_id = self._run_for(a, session_id, run_id)
            data = self._metrics(session_id, run_id, _names(a), a.group_by)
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
        data |= {"results_by_regime": by_regime["metrics"], "difference_between_groups": by_regime["difference_between_groups"]}
        data["note"] = "The rate counts only trades with a bullish or bearish trend. A counter-trend trade is not necessarily a poor trade."
        return data, []

    # ---- market data
    def _market(self, a: MarketArgs, *_):
        if a.request_type == "latest":
            p = self._router.latest(a.symbol)
            return {"symbol": p.symbol, "price": price(p.price), "at": f"{self._new_york(p.at)} {ZONE}", "provider": p.provider, "coverage": p.coverage_label}, []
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
            data |= {"first_open": price(first.open), "last_close": price(last.close), "highest": price(max(b.high for b in r.bars)),
                     "lowest": price(min(b.low for b in r.bars)),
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
