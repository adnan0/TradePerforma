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

from trade_performer.application.order_costs import LOOK_BACK
from trade_performer.domain.config import AnalysisConfig
from trade_performer.domain.enums import (
    Direction,
    MetricStatus,
    PnlBasis,
    Regime,
    RunType,
    Severity,
    TradeStatus,
)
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
    AROUND,
    NO_PRICES,
    NO_VOLUME,
    BarSeries,
    Measure,
    TradeQuality,
    assess_trades,
    over_stocks,
    planned_risk_reward,
    verdict,
)
from trade_performer.domain.services.findings import (
    Check,
    FindingContext,
    alignment_summary,
    check_fills,
    check_trade,
    compare_trades,
    evaluate,
    unmatched_sell,
)
from trade_performer.domain.services.order_cost import (
    OrderCostModel,
    StockFigures,
    daily_properties,
    first_day_properties,
)
from trade_performer.domain.services.regime import classify_regimes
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
QUALITY_GROUPS = ("broker", "strategy", "session", "execution_type", "peak_hour")
# Name -> (field of TradeQuality, unit, benchmark)
COSTS = {                                       # The benchmark of the expected cost is the basis of the cost model
    "expected_cost_bps": ("expected_cost_bps", "bps", None),
    "slippage_range_bps": ("slippage_range_bps", "bps", "expected cost"),
    "excess_slippage_bps": ("excess_slippage_bps", "bps", "expected cost"),
    "excess_cost_usd": ("excess_cost_usd", "USD", "expected cost"),
}
QUALITY = {
    "arrival_slippage_bps": ("slippage_bps", "bps", "last completed one-minute bar before the order"),
    "price_improvement_bps": ("price_improvement_bps", "bps", "limit price"),
    "entry_timing_score": ("entry_timing", "score", "30-minute window around the fill"),
    "exit_timing_score": ("exit_timing", "score", "30-minute window around the fill"),
    "slippage_score": ("slippage_score", "score", None),
    "efficiency_score": ("efficiency_score", "score", None),
}
Judged = tuple[str, TradeQuality, Measure, Decimal]     # Symbol, measures, planned risk to reward, and value of a trade
NO_SOURCE = ("DATA_UNAVAILABLE: No data provider is set up, and the offline prices are not installed. README.md shows how to do both, under \"Settings\" and "
             "\"Demo prices\".")
LATE = timedelta(minutes=20)                            # The free plan of Alpaca has a price only after 16 minutes
LOOK_AGAIN = timedelta(minutes=15)                      # For prices that were missing. Alpaca is not asked for the same ones earlier than this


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
    metrics: dict[str, MetricResult]
    regime: RegimeResult | None
    bars: list[Bar]                             # One-minute prices around the fills. Empty when the provider does not allow them on screen
    sources: list[MarketDataResult]
    warnings: list[str]
    stock: StockFigures | None = None           # What the expected cost was calculated from


@dataclass(frozen=True, slots=True)
class TradeCheck:
    """What the finding rules say about one trade of the blotter, or about a sell without an opening trade. It is not stored."""
    checks: tuple[Check, ...]
    regime: RegimeResult | None
    at: datetime                                # When it was calculated
    again_at: datetime | None                   # When to look again, because prices were missing or the time after the last fill was not over
    has_prices: bool                            # False: at least one fill could not be compared with the market
    findings: tuple[Finding, ...] = ()          # Of this trade alone, those to review first
    patterns: tuple[Finding, ...] = ()          # Of several trades together, and this is one of them


@dataclass(frozen=True, slots=True)
class _Measured:
    """Trades beside the market: what the results and the findings are made from."""
    regimes: dict[UUID, RegimeResult]
    bars: dict[str, BarSeries]
    stocks: dict[UUID, StockFigures | str]
    quality: dict[UUID, TradeQuality]
    used: dict[UUID, MarketDataResult]
    missing: set[str]                           # Symbols without prices for at least one of the days
    warnings: list[str]

    @property
    def hidden(self) -> set[str]:
        """Symbols whose one-minute prices may be used but not shown."""
        return {x.symbol for x in self.used.values() if x.interval is Interval.MINUTE and not x.display_allowed}


class RunAnalysis:
    def __init__(self, db: Database, router: MarketDataRouter, clock: SessionClock, defaults: AnalysisConfig, order_cost: OrderCostModel | None = None):
        """Without `order_cost` there is no expected cost, and slippage is scored with a fixed limit."""
        self._db, self._router, self._clock, self.defaults, self._order_cost = db, router, clock, defaults, order_cost
        self._checked: dict[UUID, dict[tuple, TradeCheck]] = {}         # By session, then by the fills of a trade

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

        measured = self._measure(trades, config, clock)
        regimes, quality, used = measured.regimes, measured.quality, measured.used
        warnings += measured.warnings

        def regime(x: Trade) -> str:
            return regimes[x.trade_id].label.value if x.trade_id in regimes else Regime.UNAVAILABLE.value
        groupings = GROUPS | {"regime": regime, "strategy_regime": lambda x: None if x.strategy_id is None else f"{x.strategy_id} / {regime(x)}"}
        closed = [x for x in trades if x.status is TradeStatus.CLOSED]
        results = m.outcome_metrics(trades, basis, config.sample, starting_equity)
        results += self._quality_metrics(closed, quality, config)
        for name, key in groupings.items():
            results += m.grouped_metrics(trades, basis, config.sample, name, key)
        results += m.group_difference_chance(closed, basis, config.sample, groupings)
        results += self._alignment(trades, regimes)
        findings, not_evaluated = evaluate(FindingContext(trades, basis, config, clock, regimes, measured.bars, quality, measured.hidden))
        if not_evaluated:
            warnings.append("NOT_EVALUATED: These rules have no limit set: " + ", ".join(x.split(".")[1] for x in not_evaluated) + ".")

        per_trade = [r for x in trades for r in self._trade_metrics(x, quality[x.trade_id])]
        result = AnalysisResult(run_id, basis, trades, results, findings, not_evaluated, regimes, warnings, list(used.values()))
        parameters = {"config": config.model_dump(mode="json"), "filters": repo.jsonable(filters.as_dict()), "basis": basis.value,
                      "starting_equity": repo.jsonable(starting_equity), "not_evaluated": not_evaluated,
                      "market_data": [str(k) for k in used if k], "order_cost_model": self._order_cost and self._order_cost.versions}
        self._save(result, session_id, list(import_ids), parameters, started, per_trade)
        return result

    def one_symbol(self, session_id: UUID, run_id: UUID, symbol: str, group_by: str | None = None, start: date | None = None,
                   end: date | None = None) -> tuple[list[Trade], list[Trade], list[MetricResult]]:
        """The closed and the open trades of a saved run in one symbol and the results of the closed ones, from the same fills, filters, settings, and
        formulas. Nothing is saved, and no market data is needed, so there is no slippage, expected cost, timing, or market trend."""
        with self._db.session() as s:
            run = repo.get_run(s, run_id, session_id)
            stored, executions = run.parameters, repo.load_executions(s, session_id, list(run.import_ids))
        config, saved = self.defaults.override(stored["config"]), AnalysisFilter.from_dict(stored["filters"])
        clock, wanted = SessionClock(config.session), replace(saved, start=start or saved.start, end=end or saved.end)
        trades = [x for x in build_trades(clock.stamp(e) for e in executions).trades if x.symbol == symbol and wanted.accepts(x)]
        closed, still_open = ([x for x in trades if x.status is status] for status in (TradeStatus.CLOSED, TradeStatus.OPEN))
        basis = PnlBasis(stored["basis"])
        if not closed:
            return closed, still_open, []
        if group_by:
            key = GROUPS[group_by]
            return closed, still_open, (m.grouped_metrics(closed, basis, config.sample, group_by, key)
                                        + m.group_difference_chance(closed, basis, config.sample, {group_by: key}))
        return closed, still_open, m.outcome_metrics(closed, basis, config.sample)

    def one_trade(self, trade: Trade) -> TradeAnalysis:
        """What a run says about this trade, from the same formulas and default settings. Nothing is saved. Its findings come from `check`."""
        x = self._measure([trade], self.defaults, self._clock)
        stock, bars = x.stocks.get(trade.trade_id, NO_PRICES), x.bars.get(trade.symbol)
        return TradeAnalysis(trade, {k.metric_name: k for k in self._trade_metrics(trade, x.quality[trade.trade_id])}, x.regimes.get(trade.trade_id),
                             bars.bars if bars and trade.symbol not in x.hidden else [], list(x.used.values()), x.warnings, None if isinstance(stock, str) else stock)

    def check(self, session_id: UUID, trades: Sequence[Trade], sells: Sequence[Fill] = ()) -> dict[str, TradeCheck]:
        """The findings of every trade in the blotter and of its sells without an opening trade, each by the fill that comes first. So a new trade has its findings
        at once, without a run. Nothing is saved. What was calculated is remembered, so only new and changed trades take time, and those whose prices were missing."""
        config, basis, now = self.defaults, m.choose_basis(trades), datetime.now(UTC)
        alone = [Trade(f.execution.symbol, Direction.SHORT, (f,), (), TradeStatus.OPEN) for f in sells]          # Only to compare the fill with the market
        sold, everything = {x.trade_id for x in alone}, [*trades, *alone]
        keys = {x.trade_id: (basis, *((f.execution.execution_id, f.quantity) for f in x.entries + x.exits)) for x in everything}
        known = {k: c for k, c in self._checked.get(session_id, {}).items() if c.again_at is None or c.again_at > now}
        if new := [x for x in everything if keys[x.trade_id] not in known]:
            measured = self._measure(new, config, self._clock)
            ctx = FindingContext(new, basis, config, self._clock, measured.regimes, measured.bars, measured.quality, measured.hidden)
            for x in new:
                checks, regime = (check_fills if x.trade_id in sold else check_trade)(ctx, x), measured.regimes.get(x.trade_id)
                complete = max(f.execution.executed_at for f in x.entries + x.exits) + self._margin(config) + LATE
                known[keys[x.trade_id]] = TradeCheck(tuple(checks), regime, now, now + LOOK_AGAIN if x.symbol in measured.missing or complete > now else None,
                                                     all(f.low is not None for f in measured.quality[x.trade_id].fills))
        self._checked[session_id] = known = {k: known[k] for k in keys.values()}

        own, shared = defaultdict(list), defaultdict(list)
        regimes = {x.trade_id: r for x in trades if (r := known[keys[x.trade_id]].regime)}
        for f in compare_trades(FindingContext(trades, basis, config, self._clock, regimes)):
            for i in f.trade_ids:
                (own if len(f.trade_ids) == 1 else shared)[i].append(f)
        out = {}
        for x in everything:
            c = known[keys[x.trade_id]]
            found = [*([unmatched_sell(x.entries[0], trades)] if x.trade_id in sold else []), *(f for one in c.checks for f in one.findings), *own[x.trade_id]]
            out[str(x.first.execution_id)] = replace(c, findings=tuple(sorted(found, key=lambda f: f.severity is Severity.INFO)), patterns=tuple(shared[x.trade_id]))
        return out

    # ---- inputs
    def _measure(self, trades: list[Trade], config: AnalysisConfig, clock: SessionClock) -> _Measured:
        warnings, used, daily, missing = [], {}, {}, set()
        regimes = self._regimes(trades, config, warnings, used, daily, missing)
        bars = self._minute_bars(trades, config, warnings, used, daily, missing)
        stocks = self._stocks(trades, daily, bars)
        if not self._router.sources:                        # The same reason for every symbol
            warnings = [NO_SOURCE]
        return _Measured(regimes, bars, stocks, assess_trades(trades, bars, clock, config, self._order_cost, stocks), used, missing, warnings)

    @staticmethod
    def _margin(config: AnalysisConfig) -> timedelta:
        """How far before and after a fill the measures and the findings look."""
        return timedelta(minutes=1) + max(AROUND, timedelta(minutes=max(
            config.timing.window_minutes, config.slippage.max_reference_age_minutes + 1, config.findings.premature_exit_minutes)))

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

    @staticmethod
    def _is_first_day(x: Trade, daily: dict[str, list[Bar]]) -> bool:
        """No daily price is known from before the trade, as on the first day of trading."""
        return not any(b.start.date() < x.entry_trade_date for b in daily.get(x.symbol, ()))

    def _stocks(self, trades: list[Trade], daily: dict[str, list[Bar]], series: dict[str, BarSeries]) -> dict[UUID, StockFigures | str]:
        """What the cost model calculates for the stock of each trade, or why it cannot. It uses the average fill price of the trade, and the trading volume and the
        range of the days before it. On the first day of trading these come from the one-minute prices before the first order."""
        if self._order_cost is None:
            return {}
        by_day: dict[tuple[str, date], tuple[float, float, int] | None] = {}
        out: dict[UUID, StockFigures | str] = {}
        known: list[tuple[UUID, tuple[float, float, float, int]]] = []
        for x in trades:
            key, fills = (x.symbol, x.entry_trade_date), x.entries + x.exits
            if key not in by_day:
                by_day[key] = daily_properties(daily.get(x.symbol, ()), x.entry_trade_date)
            found = by_day[key]
            if found is None and self._is_first_day(x, daily) and (bars := series.get(x.symbol)):
                opened, at = self._clock.hours(x.entry_trade_date)[0], x.first.order_time or x.entry_at
                found = first_day_properties(bars.between(opened, at), opened, at)
            if found is None:
                out[x.trade_id] = NO_PRICES if self._is_first_day(x, daily) else NO_VOLUME
            else:
                known.append((x.trade_id, (float(sum(f.value for f in fills) / sum(f.quantity for f in fills)), *found)))
        return out | dict(zip((i for i, _ in known), self._order_cost.stocks([properties for _, properties in known])))

    def _regimes(self, trades, config, warnings, used, daily, missing) -> dict[UUID, RegimeResult]:
        """The market trend on the entry day of each trade. The daily prices are kept in `daily`."""
        by_symbol: dict[str, list[Trade]] = defaultdict(list)
        for x in trades:
            by_symbol[x.symbol].append(x)
        entered = {symbol: sorted({x.entry_trade_date for x in group}) for symbol, group in by_symbol.items()}
        lookback = max(config.regime.lookback, LOOK_BACK if self._order_cost else 0)            # The trend may use fewer days than the cost model
        found = self._router.daily_history_by_symbol({symbol: (days[0], days[-1]) for symbol, days in entered.items()}, lookback)
        out: dict[UUID, RegimeResult] = {}
        for symbol, group in by_symbol.items():
            data = found[symbol]
            if isinstance(data, DataUnavailable):
                missing.add(symbol)
                warnings.append(f"{data.code}: No market trend for {symbol}. {data.message}. " + "; ".join(data.reasons))
                continue
            used[data.reference_id], daily[symbol] = data, data.bars
            bars = [DailyBar(b.start.date(), b.open, b.high, b.low, b.close, b.volume) for b in data.bars]
            labels = classify_regimes(symbol, entered[symbol], bars, config.regime, config.volatility, data.adjustment_mode == "splits")
            unknown = [r for r in labels.values() if r.label is Regime.UNAVAILABLE]
            if unknown:
                warnings.append(f"REGIME_UNAVAILABLE: No market trend for {symbol} on {len(unknown)} of {len(labels)} dates. {unknown[0].reason}.")
            out |= {x.trade_id: labels[x.entry_trade_date] for x in group}
        return out

    def _minute_bars(self, trades, config, warnings, used, daily, missing) -> dict[str, BarSeries]:
        """Bars for every date with a fill. Only the part around that day's fills is loaded, which is all the measures use. On the first day of trading it starts at
        the open, because the properties of the stock are calculated from these prices then."""
        margin = self._margin(config)
        needed: dict[str, dict[date, list[datetime]]] = defaultdict(lambda: defaultdict(list))
        fills = [f.execution for x in trades for f in x.entries + x.exits]
        for e in fills:
            needed[e.symbol][e.trade_date].append(e.executed_at)
        for e in fills:                                     # An order can be older than its fill, even by days
            if e.order_time and (day := self._clock.classify(e.order_time)[0]) in needed[e.symbol]:
                needed[e.symbol][day].append(e.order_time)
        for x in trades:
            if self._order_cost and self._is_first_day(x, daily):
                needed[x.symbol][x.entry_trade_date].append(self._clock.hours(x.entry_trade_date)[0])
        found = self._router.minute_days({(symbol, day): (min(times) - margin, max(times) + margin) for symbol, days in needed.items() for day, times in sorted(days.items())})
        series = {}
        for symbol, days in needed.items():
            bars, failed, reason = [], 0, ""
            for day in sorted(days):
                data = found[symbol, day]
                if isinstance(data, DataUnavailable):
                    failed, reason = failed + 1, "; ".join(data.reasons)
                else:
                    used[data.reference_id] = data
                    bars += data.bars
            if failed:
                missing.add(symbol)
                warnings.append(f"DATA_UNAVAILABLE: No one-minute bars for {symbol} on {failed} of {len(days)} dates. {reason}")
            if bars:
                series[symbol] = BarSeries(bars)
        return series

    # ---- results
    def _quality_metrics(self, closed: list[Trade], quality: dict[UUID, TradeQuality], config: AnalysisConfig) -> list[MetricResult]:
        """Averages over the trades where the measure exists, with that count as the sample size. Slippage is weighted by value."""
        groups: list[tuple[str | None, str | None, list[Trade]]] = [(None, None, closed)]
        for g in QUALITY_GROUPS:
            members: dict[str, list[Trade]] = defaultdict(list)
            for x in closed:
                if (v := GROUPS[g](x)) is not None:
                    members[v].append(x)
            groups += [(g, v, members[v]) for v in sorted(members)]
        judged: dict[UUID, Judged] = {x.trade_id: (x.symbol, quality[x.trade_id], planned_risk_reward(x), x.quantity * x.avg_entry) for x in closed}
        out = []
        for group_by, group_value, group in groups:
            of_group = [judged[x.trade_id] for x in group]
            for name, value, count, flags in self._averages(of_group) + self._costs(of_group):
                unit, benchmark = self._unit_and_benchmark(name)
                if count < config.sample.low_warning:
                    flags |= {m.LOW_SAMPLE}
                if 0 < count < len(group):
                    flags |= {"PARTIAL_COVERAGE"}
                out.append(MetricResult(name, value, unit, count, MetricStatus.UNAVAILABLE if value is None else MetricStatus.OK, benchmark=benchmark,
                                        group_by=group_by, group_value=group_value, warnings=tuple(sorted(flags))))
        return out

    @staticmethod
    def _averages(group: list[Judged]) -> list[tuple[str, Decimal | None, int, set[str]]]:
        """Name, average, number of trades, and warnings."""
        out = []
        for name, attr, unit in [(name, attr, unit) for name, (attr, unit, _) in QUALITY.items()] + [("planned_risk_reward", None, "ratio")]:
            chosen = [(q, value if unit == "bps" else Decimal(1)) for _, of_trade, planned, value in group
                      if (q := getattr(of_trade, attr) if attr else planned).value is not None]
            average = sum((q.value * w for q, w in chosen), Decimal(0)) / sum(w for _, w in chosen) if chosen else None
            out.append((name, average, len(chosen), {w for q, _ in chosen for w in q.warnings}))
        return out

    def _costs(self, group: list[Judged]) -> list[tuple[str, Decimal | None, int, set[str]]]:
        """The same for the measures of COSTS, all four over the same trades: those with slippage and an expected cost. Each trade counts with its value, as in
        arrival slippage. So the slippage of these trades is the expected cost plus the difference. The normal range is that of all of them together. It is
        narrower than that of one trade, because price movement evens out, and so do the errors of the expected cost over different stocks."""
        both = [(symbol, q, value) for symbol, q, _, value in group if q.normal is not None]
        if not both:
            return [(name, None, 0, set()) for name in COSTS]
        total, normal = sum(value for *_, value in both), over_stocks([(symbol, q.normal, float(value)) for symbol, q, value in both], self._order_cost)
        cost, excess = (sum((getattr(q, name).value * value for _, q, value in both), Decimal(0)) / total for name in ("expected_cost_bps", "excess_slippage_bps"))
        values = cost, normal.half_width, excess, sum((q.excess_cost_usd.value for _, q, _ in both), Decimal(0))
        return [(name, value, len(both), set(normal.warnings) | ({verdict(excess, normal.half_width)} if name == "excess_slippage_bps" else set()))
                for name, value in zip(COSTS, values)]

    def _unit_and_benchmark(self, name: str) -> tuple[str, str | None]:
        if name == "planned_risk_reward":
            return "ratio", None
        _, unit, benchmark = (QUALITY | COSTS)[name]
        return unit, self._order_cost.basis if name == "expected_cost_bps" and self._order_cost else benchmark

    @staticmethod
    def _alignment(trades: list[Trade], regimes: dict[UUID, RegimeResult]) -> list[MetricResult]:
        counts = alignment_summary(trades, regimes)
        out = [MetricResult(f"regime_{k}_count", Decimal(v), "count", len(trades)) for k, v in counts.items()]
        judged = counts["aligned"] + counts["counter_regime"]
        rate = Decimal(counts["aligned"] * 100) / judged if judged else None
        out.append(MetricResult("regime_alignment_rate", rate, "%", judged, MetricStatus.OK if judged else MetricStatus.UNAVAILABLE))
        return out

    def _trade_metrics(self, x: Trade, q: TradeQuality) -> list[MetricResult]:
        def make(name: str, measure: Measure, unit: str, benchmark: str | None = None) -> MetricResult:
            ok = measure.value is not None
            return MetricResult(name, measure.value, unit, int(ok), MetricStatus.OK if ok else MetricStatus.UNAVAILABLE, benchmark=benchmark,
                                trade_id=x.trade_id, warnings=measure.warnings if ok else (measure.reason,))
        return [make(name, getattr(q, attr), *self._unit_and_benchmark(name)) for name, (attr, _, _) in (QUALITY | COSTS).items()] + [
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
