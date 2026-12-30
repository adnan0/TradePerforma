"""The finding rules: those of SRS Section 8.6, and fill prices, slippage, and sells without a purchase. Wording describes trades, never the trader (FR-STR-006).

Some rules look at one trade, others compare trades with each other. A rule for one trade always answers: it has a finding, or says what is in order, or why it
could not be applied. So "no finding" is never confused with "not checked".
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from statistics import median
from uuid import UUID

from ..config import AnalysisConfig
from ..enums import Direction, ExecutionType, FindingType, PnlBasis, Regime, Severity, Side, TradeStatus
from ..models import Fill, Finding, RegimeResult, Trade
from .execution_quality import ABOVE, BELOW, NO_MINUTES, AroundFill, BarSeries, TradeQuality, planned_risk_reward
from .regime import alignment
from .sessions import SessionClock

DONE = {Side.BUY: "bought", Side.SELL: "sold", Side.SELL_SHORT: "sold short"}
MOST_FILLS = 3                                          # Named in one finding. An order of an algorithm can have many more


@dataclass(slots=True)
class FindingContext:
    trades: Sequence[Trade]
    basis: PnlBasis
    config: AnalysisConfig
    clock: SessionClock
    regimes: Mapping[UUID, RegimeResult] = field(default_factory=dict)
    minute_bars: Mapping[str, BarSeries] = field(default_factory=dict)
    quality: Mapping[UUID, TradeQuality] = field(default_factory=dict)
    hidden: Collection[str] = ()                        # Symbols whose market prices may be used but not shown

    @property
    def closed(self) -> list[Trade]:
        return [t for t in self.trades if t.status is TradeStatus.CLOSED]


@dataclass(frozen=True, slots=True)
class Check:
    """What one rule says about one trade."""
    rule: str                                           # In words, for example `Market trend`
    text: str = ""                                      # What is in order, or why the rule was not applied
    findings: tuple[Finding, ...] = ()
    done: bool = True


def evaluate(ctx: FindingContext) -> tuple[list[Finding], list[str]]:
    """Return the findings and the names of rules that could not be evaluated."""
    rules = ctx.config.rules
    not_evaluated = [f"rules.{name}" for name in ("min_risk_reward", "max_loss_per_trade", "max_position_value", "allowed_sessions")
                     if getattr(rules, name) is None]
    return [f for t in ctx.trades for check in check_trade(ctx, t) for f in check.findings] + compare_trades(ctx), not_evaluated


def check_trade(ctx: FindingContext, t: Trade) -> list[Check]:
    """The rules that need only this trade and its market prices. Without the ones that have nothing to say about it, such as the exit of an open trade."""
    return [check for rule in (_fill_prices, _slippage, _trend, _risk_reward, _limits, _exit) if (check := rule(ctx, t))]


def check_fills(ctx: FindingContext, t: Trade) -> list[Check]:
    """The rules that also fit a sell without a purchase, because they look at each fill alone."""
    return [_fill_prices(ctx, t), _slippage(ctx, t)]


def compare_trades(ctx: FindingContext) -> list[Finding]:
    """The rules that compare trades with each other. A finding about a single trade names only that one."""
    return [f for rule in (_anomalies, _repeated_counter_trend, _false_signals, _drift) for f in rule(ctx)]


# ---- numbers in words
def _price(value: Decimal) -> str:
    """Two to four decimals, as many as it needs."""
    text = f"{value:,.4f}"
    return text[:-2] + text[-2:].rstrip("0")


def _shares(value: Decimal) -> str:
    return f"{value.normalize():,f}"


def _bps(value: Decimal) -> str:
    return f"{round(value, 1) + 0:,.1f}"                # Adding 0 turns -0.0 into 0.0


# ---- rules for one trade
def _outside_market(ctx: FindingContext, t: Trade) -> list[AroundFill]:
    q = ctx.quality.get(t.trade_id)
    return [x for x in q.fills if x.is_off_market(ctx.config.timing.range_tolerance_bps)] if q else []


def _fill_prices(ctx, t) -> Check:
    """Did the market trade at this price around the time of the fill? If not, the price, the time, or the symbol is most likely wrong."""
    rule, minutes, far = "Fill prices", ctx.config.timing.window_minutes, _outside_market(ctx, t)
    if not far:
        fills = ctx.quality[t.trade_id].fills if t.trade_id in ctx.quality else ()
        unknown = next((x.reason for x in fills if x.low is None), "" if fills else NO_MINUTES)
        return Check(rule, unknown or f"Within the market prices from {minutes} minutes before to {minutes} minutes after each fill", done=not unknown)

    def described(x: AroundFill) -> str:
        e, at = x.execution, x.execution.executed_at.astimezone(ctx.clock.tz)
        market = "" if t.symbol in ctx.hidden else f" ({_price(x.low)} to {_price(x.high)})"
        return (f"{DONE[e.side]} at {_price(e.price)} on {at:%Y-%m-%d} at {at:%H:%M}, {x.outside_bps / 100:,.2f}% {'above' if e.price > x.high else 'below'} the market{market}")
    more = f"; and {len(far) - MOST_FILLS} more fills" if len(far) > MOST_FILLS else ""
    return Check(rule, findings=(Finding(
        FindingType.OFF_MARKET_PRICE, Severity.WARNING,
        f"{t.symbol}: {'; '.join(map(described, far[:MOST_FILLS]))}{more}. The price or the time may be wrong. Market prices are from {minutes} minutes before to "
        f"{minutes} minutes after each fill.",
        {"fills": [{"execution_id": x.execution.execution_id, "price": x.execution.price, "at": x.execution.executed_at, "low": x.low, "high": x.high,
                    "outside_bps": x.outside_bps} for x in far]},
        {"window_minutes": minutes, "range_tolerance_bps": ctx.config.timing.range_tolerance_bps}, (t.trade_id,), t.strategy_id),))


def _slippage(ctx, t) -> Check:
    rule, q = "Slippage", ctx.quality.get(t.trade_id)
    if q is None or q.excess_slippage_bps.value is None:
        return Check(rule, q.excess_slippage_bps.reason if q else NO_MINUTES, done=False)
    if _outside_market(ctx, t):
        return Check(rule, "It has no meaning while a fill price is outside the market", done=False)
    slippage, cost, half, extra = q.slippage_bps.value, q.expected_cost_bps.value, q.slippage_range_bps.value, q.excess_cost_usd.value
    normal, verdict = f"the normal range of {_bps(cost - half)} to {_bps(cost + half)} bps", q.excess_slippage_bps.warnings
    if ABOVE not in verdict:
        return Check(rule, f"{_bps(slippage)} bps, {'better than' if BELOW in verdict else 'within'} {normal}")
    return Check(rule, findings=(Finding(
        FindingType.HIGH_SLIPPAGE, Severity.WARNING,
        f"{t.symbol}: slippage of {_bps(slippage)} bps is above {normal} for orders like these. They cost {extra:,.2f} USD more than usual.",
        {"slippage_bps": slippage, "expected_cost_bps": cost, "half_width_bps": half, "excess_cost_usd": extra}, {}, (t.trade_id,), t.strategy_id),))


def _is_counter(ctx: FindingContext, t: Trade) -> bool:
    r = ctx.regimes.get(t.trade_id)
    return r is not None and alignment(t.direction, r.label) is False


def _trend(ctx, t) -> Check:
    rule, r = "Market trend", ctx.regimes.get(t.trade_id)
    if r is None or r.label is Regime.UNAVAILABLE:
        return Check(rule, r.reason if r else "No daily market data", done=False)
    if not _is_counter(ctx, t):
        return Check(rule, "Neutral on the entry day" if r.label is Regime.NEUTRAL else f"{r.label.capitalize()} on the entry day, in the direction of the trade")
    return Check(rule, findings=(Finding(
        FindingType.COUNTER_REGIME, Severity.INFO,
        f"{t.direction.capitalize()} {t.symbol} was opened while the daily trend was {r.label.lower()}. This describes the setup and does not mean the trade was poor.",
        {"regime": r.label, "close": r.close, "sma_fast": r.sma_fast, "sma_slow": r.sma_slow, "rsi": r.rsi}, {"method_version": r.method_version},
        (t.trade_id,), t.strategy_id),))


def _risk_reward(ctx, t) -> Check:
    rule, minimum, m = "Planned risk/reward", ctx.config.rules.min_risk_reward, planned_risk_reward(t)
    if minimum is None or m.value is None:
        return Check(rule, m.reason or "No minimum is set", done=False)
    if m.value >= minimum:
        return Check(rule, f"The planned reward is {m.value:.2f} times the planned risk, and the minimum is {minimum}")
    return Check(rule, findings=(Finding(
        FindingType.LOW_RISK_REWARD, Severity.WARNING, f"{t.symbol}: planned reward was {m.value:.2f} times the planned risk, below the {minimum} minimum.",
        {"risk_reward": m.value, "entry": t.avg_entry, "stop": t.first.planned_stop_price, "target": t.first.planned_target_price},
        {"min_risk_reward": minimum}, (t.trade_id,), t.strategy_id),))


def _limits(ctx, t) -> Check:
    rules, pnl, value = ctx.config.rules, t.pnl(ctx.basis), _peak_value(t)

    def violations() -> Iterator[tuple[str, object, object, str]]:
        if rules.max_loss_per_trade is not None and pnl is not None and pnl < -rules.max_loss_per_trade:
            yield "max_loss_per_trade", rules.max_loss_per_trade, pnl, f"loss of {-pnl:.2f} exceeded the {rules.max_loss_per_trade} limit."
        if rules.max_position_value is not None and value > rules.max_position_value:
            yield "max_position_value", rules.max_position_value, value, f"position value of {value:.2f} exceeded the {rules.max_position_value} limit."
        if rules.allowed_sessions is not None and t.entry_bucket not in rules.allowed_sessions:
            yield "allowed_sessions", list(rules.allowed_sessions), t.entry_bucket, f"entered during {t.entry_bucket}, outside the allowed sessions."
    known = any(limit is not None for limit in (rules.max_loss_per_trade, rules.max_position_value, rules.allowed_sessions))
    return Check("Limits", "Within the limits that are set" if known else "No limit is set", tuple(
        Finding(FindingType.RULE_VIOLATION, Severity.WARNING, f"{t.symbol}: {text}", {"rule": name, "actual": actual}, {name: limit}, (t.trade_id,), t.strategy_id)
        for name, limit, actual, text in violations()), known)


def _peak_value(t: Trade) -> Decimal:
    """Largest value held at entry cost, following fills in time order."""
    events = sorted([(f.execution.executed_at, 0, f) for f in t.entries] + [(f.execution.executed_at, 1, f) for f in t.exits],
                    key=lambda x: (x[0], x[1]))
    size = peak = Decimal(0)
    for _, is_exit, f in events:
        size += -f.quantity if is_exit else f.quantity
        peak = max(peak, size)
    return peak * t.avg_entry


def _exit(ctx, t) -> Check | None:
    """Did the price move on after the exit, by at least what the trade had captured? Only for trades with a gain."""
    if t.status is not TradeStatus.CLOSED:
        return None
    rule, minutes, bars = "Exit", ctx.config.findings.premature_exit_minutes, ctx.minute_bars.get(t.symbol)
    captured = t.direction.sign * (t.avg_exit - t.avg_entry)
    if t.pnl(ctx.basis) <= 0 or captured <= 0:
        return None
    after = bars.between(t.exit_at, min(t.exit_at + timedelta(minutes=minutes), ctx.clock.session_limits(t.exit_at)[1])) if bars else ()
    if not after:
        return Check(rule, "No market prices after the exit", done=False)
    best = max(b.high for b in after) if t.direction.sign > 0 else min(b.low for b in after)
    missed = t.direction.sign * (best - t.avg_exit)
    if missed < captured:
        return Check(rule, f"The trade captured {captured:.2f} per share. Within {minutes} minutes of the exit, the price moved a further {max(missed, Decimal(0)):.2f}")
    return Check(rule, findings=(Finding(
        FindingType.PREMATURE_EXIT, Severity.INFO,
        f"{t.symbol}: price moved a further {missed:.2f} per share within {minutes} minutes of the exit, compared with {captured:.2f} captured.",
        {"captured_per_share": captured, "further_move": missed}, {"premature_exit_minutes": minutes}, (t.trade_id,), t.strategy_id),))


def unmatched_sell(fill: Fill, trades: Sequence[Trade]) -> Finding:
    """A sell that closes nothing, with the most likely reason. The other trades of the blotter show whether a position in this symbol is open."""
    e, held = fill.execution, [t for t in trades if t.symbol == fill.execution.symbol and t.direction is Direction.LONG and t.status is TradeStatus.OPEN]

    def differences(t: Trade) -> list[str]:
        names = [(name, theirs, own) for name, theirs, own in (("broker", t.broker, e.broker), ("strategy", t.strategy_id, e.strategy_id)) if theirs != own]
        return [f"The open position in {e.symbol} has {f'{name} {theirs}' if theirs else f'no {name}'}, and this sell has {f'{name} {own}' if own else f'no {name}'}."
                for name, theirs, own in names] + ([f"The open position in {e.symbol} was opened later than this sell."] if t.entry_at > e.executed_at else [])
    if fill.quantity < e.quantity:
        what = f"{_shares(fill.quantity)} of the {_shares(e.quantity)} shares sold have no opening trade, because the position was smaller."
    else:
        what = "this sell has no opening trade, so it has no result."
    why = min(map(differences, held), key=len, default=[f"There is no open position in {e.symbol}."])
    same = " A sell closes a position only when symbol, broker, and strategy are the same." if any(" has " in x for x in why) else ""
    return Finding(FindingType.NO_OPENING_TRADE, Severity.WARNING, f"{e.symbol}: {what} {' '.join(why)}{same}",
                   {"quantity": fill.quantity, "broker": e.broker, "strategy_id": e.strategy_id}, {}, (), e.strategy_id)


# ---- rules that compare trades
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
