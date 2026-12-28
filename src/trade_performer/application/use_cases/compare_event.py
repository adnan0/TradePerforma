"""Historical Market Events Comparison (SRS Section 10). The feature flag is checked here as well as in the interface."""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from statistics import mean, stdev
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from trade_performer.domain.config import EventsConfig
from trade_performer.domain.enums import RunType
from trade_performer.domain.models import FORMULA_VERSION, Bar
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database

from ..errors import AppError, DataUnavailable, FeatureDisabled, MaintainerOnly

FLAG = "historical_event_comparison_enabled"
USER_METRICS = ("trade_count", "win_rate", "expectancy_per_trade", "total_pnl", "max_drawdown")


class FeatureFlags:
    """The value from the settings file counts until an administrator changes the switch. Only a change is stored."""

    def __init__(self, db: Database, initial: bool):
        self._db, self._initial = db, initial

    def is_enabled(self) -> bool:
        with self._db.session() as s:
            row = s.get(t.FeatureSetting, FLAG)
            return self._initial if row is None else row.boolean_value

    def set(self, value: bool, is_maintainer: bool) -> None:
        if not is_maintainer:
            raise MaintainerOnly("Only an administrator can change this setting.")
        new = {"boolean_value": value, "updated_at": datetime.now(UTC), "updated_by": "maintainer"}
        with self._db.session() as s:
            s.execute(insert(t.FeatureSetting).values(setting_key=FLAG, **new).on_conflict_do_update(index_elements=["setting_key"], set_=new))
            repo.audit(s, "maintainer", "SET_FLAG", FLAG, "ON" if value else "OFF")


@dataclass(frozen=True, slots=True)
class PeriodContext:
    start: date
    end: date
    trading_days: int
    total_return_pct: float | None
    annualized_volatility_pct: float | None
    max_drawdown_pct: float | None
    relative_volume: float | None


@dataclass(slots=True)
class EventComparison:
    run_id: UUID
    event: str
    symbol: str
    provider: str
    coverage: str
    adjustment: str
    event_period: PeriodContext
    user_period: PeriodContext
    user_metrics: dict[str, dict]
    overlaps_user_trades: bool
    limitations: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return repo.jsonable({k: v for k, v in asdict(self).items()})


def period_context(bars: Sequence[Bar], start: date, end: date, context_sessions: int) -> PeriodContext:
    """Four market measures. The return and volatility include the move from the last close before the period."""
    inside = [b for b in bars if start <= b.start.date() <= end]
    before = [b for b in bars if b.start.date() < start]
    if not inside:
        raise DataUnavailable("There are no daily bars inside the period.")
    closes = [float(b.close) for b in before[-1:] + inside]
    returns = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    peak, worst = closes[0], 0.0
    for c in closes:
        peak = max(peak, c)
        worst = max(worst, 1 - c / peak)
    now, then = [b.volume for b in inside], [b.volume for b in before[-context_sessions:]]
    known = None not in now + then and len(then) == context_sessions and sum(then) > 0
    return PeriodContext(inside[0].start.date(), inside[-1].start.date(), len(inside),
                         round((closes[-1] / closes[0] - 1) * 100, 2) if len(closes) > 1 else None,
                         round(stdev(returns) * math.sqrt(252) * 100, 2) if len(returns) > 1 else None, round(worst * 100, 2),
                         round(mean(map(float, now)) / mean(map(float, then)), 2) if known else None)


class CompareHistoricalEvent:
    def __init__(self, db: Database, router: MarketDataRouter, clock: SessionClock, config: EventsConfig, flags: FeatureFlags):
        self._db, self._router, self._clock, self._config, self.flags = db, router, clock, config, flags

    def enabled(self) -> bool:
        return self.flags.is_enabled()

    def _require_enabled(self) -> None:
        if not self.enabled():
            raise FeatureDisabled("Historical event comparison is turned off.")

    def active_events(self) -> list[t.HistoricalEvent]:
        self._require_enabled()
        with self._db.session() as s:
            return list(s.scalars(select(t.HistoricalEvent).where(t.HistoricalEvent.is_active).order_by(t.HistoricalEvent.start_date)))

    def by_name(self, name: str, symbol: str, session_id: UUID, run_id: UUID) -> EventComparison:
        self._require_enabled()
        with self._db.session() as s:
            found = s.scalars(select(t.HistoricalEvent).where(t.HistoricalEvent.is_active, t.HistoricalEvent.name.icontains(name, autoescape=True))).all()
        if len(found) != 1:
            raise AppError("No single active event matches that name.", "UNKNOWN_EVENT")
        return self.execute(found[0].event_id, symbol, session_id, run_id)

    def execute(self, event_id: UUID, symbol: str, session_id: UUID, run_id: UUID) -> EventComparison:
        self._require_enabled()
        started = datetime.now(UTC)
        with self._db.session() as s:
            run = repo.get_run(s, run_id, session_id)
            event = s.get(t.HistoricalEvent, event_id)
            if event is None or not event.is_active:
                raise AppError("This event is not active.", "UNKNOWN_EVENT")
            r = t.TradeRow
            first, last = s.execute(select(func.min(r.entry_at), func.max(func.coalesce(r.exit_at, r.entry_at))).where(r.run_id == run_id)).one()
            if first is None:
                raise AppError("This run has no trades.", "NO_DATA")
            symbol_days = [self._clock.classify(x)[0] for x in s.scalars(select(r.entry_at).where(r.run_id == run_id, r.symbol == symbol))]
            m = t.ExecutionMetric
            rows = s.scalars(select(m).where(m.run_id == run_id, m.trade_id.is_(None), m.group_by.is_(None), m.metric_name.in_(USER_METRICS)))
            user = {x.metric_name: {"value": None if x.value is None else f"{x.value:.2f}", "unit": x.unit, "sample_size": x.sample_size} for x in rows}
        periods = [(event.start_date, event.end_date), (self._clock.classify(first)[0], self._clock.classify(last)[0])]
        data = self._router.daily_histories(symbol, [(a, self._clock.next_session(b)) for a, b in periods], self._config.context_sessions)
        contexts = []
        for (a, b), d in zip(periods, data):
            expected = len(self._clock.sessions_between(a, b))
            c = period_context(d.bars, a, b, self._config.context_sessions)
            if c.trading_days < 0.95 * expected:
                raise DataUnavailable(f"Only {c.trading_days} of {expected} trading days are available from {a} to {b}.", code="INSUFFICIENT_COVERAGE")
            contexts.append(c)
        overlap = any(event.start_date <= d <= event.end_date for d in symbol_days)
        limits = ["An earlier event does not predict future prices or explain your results.",
                  "Market structure, liquidity, and the company itself may have changed since the event."]
        if any(c.trading_days < 20 for c in contexts):
            limits.append("One period has fewer than 20 trading days, so its volatility is a rough figure.")
        if any(c.relative_volume is None for c in contexts):
            limits.append("Relative volume is not available from this source.")
        if not symbol_days:
            limits.append(f"Your trades in this run do not include {symbol}.")
        if not overlap:
            limits.append("You have no trades during the event in this run. The comparison uses market data only.")
        result = EventComparison(uuid4(), event.name, symbol, data[0].provider, data[0].coverage_label, data[0].adjustment_mode, *contexts, user, overlap,
                                 limits)
        with self._db.session() as s:
            s.add(t.AnalysisRun(run_id=result.run_id, session_id=session_id, run_type=RunType.EVENT_COMPARISON.value, import_ids=run.import_ids,
                                event_id=event_id, parameters=repo.jsonable({"base_run_id": run_id, "symbol": symbol, "result": result.as_dict()}),
                                formula_version=FORMULA_VERSION, status="COMPLETED", warnings=limits, started_at=started, finished_at=datetime.now(UTC)))
        return result


__all__ = ["CompareHistoricalEvent", "EventComparison", "FeatureFlags", "period_context"]
