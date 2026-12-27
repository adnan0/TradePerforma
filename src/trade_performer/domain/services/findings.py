"""The eight finding rules (SRS Section 8.6). Wording describes trades, never the trader (FR-STR-006)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from statistics import median
from uuid import UUID

from ..config import AnalysisConfig
from ..enums import ExecutionType, FindingType, PnlBasis, Regime, Severity, TradeStatus
from ..models import Finding, RegimeResult, Trade
from .execution_quality import BarSeries, planned_risk_reward
from .regime import alignment
from .sessions import SessionClock


@dataclass(slots=True)
class FindingContext:
    trades: Sequence[Trade]
    basis: PnlBasis
    config: AnalysisConfig
    clock: SessionClock
    regimes: Mapping[UUID, RegimeResult] = field(default_factory=dict)
    minute_bars: Mapping[str, BarSeries] = field(default_factory=dict)

    @property
    def closed(self) -> list[Trade]:
        return [t for t in self.trades if t.status is TradeStatus.CLOSED]


def evaluate(ctx: FindingContext) -> tuple[list[Finding], list[str]]:
    """Return the findings and the names of rules that could not be evaluated."""
    rules = ctx.config.rules
    not_evaluated = [f"rules.{name}" for name in ("min_risk_reward", "max_loss_per_trade", "max_position_value", "allowed_sessions")
                     if getattr(rules, name) is None]
    findings = [f for rule in (_counter_regime, _risk_reward, _rule_violations, _anomalies, _repeated_counter_trend,
                               _premature_exits, _false_signals, _drift) for f in rule(ctx)]
    return findings, not_evaluated


def _is_counter(ctx: FindingContext, t: Trade) -> bool:
    r = ctx.regimes.get(t.trade_id)
    return r is not None and alignment(t.direction, r.label) is False


def _counter_regime(ctx):
    for t in ctx.trades:
        if _is_counter(ctx, t):
            r = ctx.regimes[t.trade_id]
            yield Finding(FindingType.COUNTER_REGIME, Severity.INFO,
                          f"{t.direction} {t.symbol} was opened while the daily trend was {r.label.lower()}. "
                          "This describes the setup and does not mean the trade was poor.",
                          {"regime": r.label, "close": r.close, "sma_fast": r.sma_fast, "sma_slow": r.sma_slow, "rsi": r.rsi},
                          {"method_version": r.method_version}, (t.trade_id,), t.strategy_id)


def _risk_reward(ctx):
    minimum = ctx.config.rules.min_risk_reward
    if minimum is None:
        return
    for t in ctx.trades:
        m = planned_risk_reward(t)
        if m.value is not None and m.value < minimum:
            yield Finding(FindingType.LOW_RISK_REWARD, Severity.WARNING,
                          f"{t.symbol}: planned reward was {m.value:.2f} times the planned risk, below the {minimum} minimum.",
                          {"risk_reward": m.value, "entry": t.avg_entry, "stop": t.first.planned_stop_price,
                           "target": t.first.planned_target_price}, {"min_risk_reward": minimum}, (t.trade_id,), t.strategy_id)


def _rule_violations(ctx):
    rules = ctx.config.rules

    def violation(t, rule, limit, actual, text):
        return Finding(FindingType.RULE_VIOLATION, Severity.WARNING, f"{t.symbol}: {text}", {"rule": rule, "actual": actual},
                       {rule: limit}, (t.trade_id,), t.strategy_id)

    for t in ctx.trades:
        pnl = t.pnl(ctx.basis)
        if rules.max_loss_per_trade is not None and pnl is not None and pnl < -rules.max_loss_per_trade:
            yield violation(t, "max_loss_per_trade", rules.max_loss_per_trade, pnl,
                            f"loss of {-pnl:.2f} exceeded the {rules.max_loss_per_trade} limit.")
        if rules.max_position_value is not None:
            value = _peak_value(t)
            if value > rules.max_position_value:
                yield violation(t, "max_position_value", rules.max_position_value, value,
                                f"position value of {value:.2f} exceeded the {rules.max_position_value} limit.")
        if rules.allowed_sessions is not None and t.entry_bucket not in rules.allowed_sessions:
            yield violation(t, "allowed_sessions", list(rules.allowed_sessions), t.entry_bucket,
                            f"entered during {t.entry_bucket}, outside the allowed sessions.")


def _peak_value(t: Trade) -> Decimal:
    """Largest value held at entry cost, following fills in time order."""
    events = sorted([(f.execution.executed_at, 0, f) for f in t.entries] + [(f.execution.executed_at, 1, f) for f in t.exits],
                    key=lambda x: (x[0], x[1]))
    size = peak = Decimal(0)
    for _, is_exit, f in events:
        size += -f.quantity if is_exit else f.quantity
        peak = max(peak, size)
    return peak * t.avg_entry


def _by_strategy(trades: Sequence[Trade]) -> dict[str, list[Trade]]:
    groups: dict[str, list[Trade]] = defaultdict(list)
    for t in trades:
        if t.strategy_id:
            groups[t.strategy_id].append(t)
    return groups


def _anomalies(ctx):
    cfg = ctx.config.findings
    for strategy, trades in _by_strategy(ctx.closed).items():
        if len(trades) < cfg.min_trades:
            continue
        pnls = [float(t.pnl(ctx.basis)) for t in trades]
        mid = median(pnls)
        mad = median(abs(p - mid) for p in pnls)
        if mad == 0:
            continue
        for t, p in zip(trades, pnls):
            z = 0.6745 * (p - mid) / mad
            if abs(z) > cfg.anomaly_z:
                yield Finding(FindingType.ANOMALOUS_RESULT, Severity.WARNING,
                              f"{strategy}: the {t.symbol} result of {p:.2f} is far from this strategy's typical {mid:.2f}.",
                              {"pnl": p, "median": mid, "modified_z": z, "sample_size": len(trades)}, {"anomaly_z": cfg.anomaly_z},
                              (t.trade_id,), strategy)


def _repeated_counter_trend(ctx):
    cfg = ctx.config.findings
    counter = sorted((t for t in ctx.trades if _is_counter(ctx, t)), key=lambda t: t.entry_at)
    if len(counter) < cfg.repeat_count:
        return
    days = ctx.clock.sessions_between(counter[0].entry_trade_date, counter[-1].entry_trade_date)
    index = {d: i for i, d in enumerate(days)}
    start = 0
    while start < len(counter):
        first = index[counter[start].entry_trade_date]
        cluster = [t for t in counter[start:] if index[t.entry_trade_date] - first < cfg.repeat_days]
        if len(cluster) >= cfg.repeat_count:
            yield Finding(FindingType.REPEATED_COUNTER_TREND, Severity.WARNING,
                          f"{len(cluster)} counter-trend entries within {cfg.repeat_days} trade dates from "
                          f"{cluster[0].entry_trade_date}.",
                          {"count": len(cluster), "from": cluster[0].entry_trade_date, "to": cluster[-1].entry_trade_date},
                          {"repeat_count": cfg.repeat_count, "repeat_days": cfg.repeat_days}, tuple(t.trade_id for t in cluster))
            start += len(cluster)                           # Report each cluster once
        else:
            start += 1


def _premature_exits(ctx):
    minutes = ctx.config.findings.premature_exit_minutes
    for t in ctx.closed:
        bars = ctx.minute_bars.get(t.symbol)
        captured = t.direction.sign * (t.avg_exit - t.avg_entry)
        if bars is None or t.pnl(ctx.basis) <= 0 or captured <= 0:
            continue
        after = bars.between(t.exit_at, min(t.exit_at + timedelta(minutes=minutes), ctx.clock.session_limits(t.exit_at)[1]))
        if not after:
            continue
        best = max(b.high for b in after) if t.direction.sign > 0 else min(b.low for b in after)
        missed = t.direction.sign * (best - t.avg_exit)
        if missed >= captured:
            yield Finding(FindingType.PREMATURE_EXIT, Severity.INFO,
                          f"{t.symbol}: price moved a further {missed:.2f} per share within {minutes} minutes of the exit, "
                          f"compared with {captured:.2f} captured.",
                          {"captured_per_share": captured, "further_move": missed}, {"premature_exit_minutes": minutes},
                          (t.trade_id,), t.strategy_id)


def _algo_by_strategy(ctx) -> dict[str, list[Trade]]:
    return _by_strategy([t for t in ctx.closed if t.execution_type is ExecutionType.ALGO])


def _false_signals(ctx):
    cfg = ctx.config.findings
    for strategy, trades in _algo_by_strategy(ctx).items():
        if len(trades) < cfg.min_trades:
            continue
        quick = [t for t in trades if t.pnl(ctx.basis) < 0 and t.holding_minutes <= cfg.false_signal_hold_minutes]
        share = len(quick) / len(trades)
        if share >= cfg.false_signal_share:
            yield Finding(FindingType.FALSE_SIGNAL_PATTERN, Severity.WARNING,
                          f"{strategy}: {share:.0%} of {len(trades)} trades were losses closed within "
                          f"{cfg.false_signal_hold_minutes} minutes, which can indicate false entry signals.",
                          {"share": share, "quick_losses": len(quick), "sample_size": len(trades)},
                          {"false_signal_share": cfg.false_signal_share, "hold_minutes": cfg.false_signal_hold_minutes},
                          tuple(t.trade_id for t in quick), strategy)


def _drift(ctx):
    cfg = ctx.config.findings
    for strategy, trades in _algo_by_strategy(ctx).items():
        if len(trades) < 2 * cfg.drift_window:
            continue
        ordered = sorted(trades, key=lambda t: t.exit_at)
        before, latest = ordered[-2 * cfg.drift_window:-cfg.drift_window], ordered[-cfg.drift_window:]
        for name, get in (("holding minutes", lambda t: t.holding_minutes), ("order quantity", lambda t: float(t.quantity))):
            old, new = median(map(get, before)), median(map(get, latest))
            if old > 0 and abs(new / old - 1) > cfg.drift_change:
                yield Finding(FindingType.POSSIBLE_DRIFT, Severity.INFO,
                              f"{strategy}: median {name} changed from {old:.1f} to {new:.1f} between the previous and the latest "
                              f"{cfg.drift_window} trades. This is a proxy; no parameter history was supplied.",
                              {"measure": name, "previous": old, "latest": new, "proxy": True},
                              {"drift_window": cfg.drift_window, "drift_change": cfg.drift_change},
                              tuple(t.trade_id for t in latest), strategy)


def alignment_summary(trades: Sequence[Trade], regimes: Mapping[UUID, RegimeResult]) -> dict[str, int]:
    counts = {"aligned": 0, "counter_regime": 0, "neutral": 0, "unavailable": 0}
    for t in trades:
        r = regimes.get(t.trade_id)
        if r is None or r.label is Regime.UNAVAILABLE:
            counts["unavailable"] += 1
        elif r.label is Regime.NEUTRAL:
            counts["neutral"] += 1
        else:
            counts["aligned" if alignment(t.direction, r.label) else "counter_regime"] += 1
    return counts
