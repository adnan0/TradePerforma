"""Outcome metrics over closed trades (SRS Section 8.4, formula set 1.2)."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import Decimal

import numpy as np

from ..config import SampleConfig
from ..enums import MetricStatus, PnlBasis, TradeStatus
from ..models import ZERO, MetricResult, Trade

LOW_SAMPLE = "LOW_SAMPLE"
MISSING_FEES = "MISSING_FEES"
ROUNDS, FEWEST_ROUNDS, CELLS, SEED = 2_000, 500, 20_000_000, 1       # For group_difference_chance. CELLS: rounds x trades that a run may take at most


def choose_basis(trades: Iterable[Trade]) -> PnlBasis:
    """Net only when every closed trade has known fees, so one run never mixes the two."""
    return PnlBasis.NET if all(t.fees is not None for t in trades if t.status is TradeStatus.CLOSED) else PnlBasis.GROSS


def max_drawdown(pnls: Sequence[Decimal], starting_equity: Decimal | None = None) -> tuple[Decimal, Decimal | None]:
    """Largest fall below the running peak, with the peak starting at 0, and its percentage when equity is known."""
    total = peak = worst = ZERO
    worst_pct = ZERO
    for p in pnls:
        total += p
        peak = max(peak, total)
        fall = peak - total
        worst = max(worst, fall)
        if starting_equity is not None:
            worst_pct = max(worst_pct, fall / (starting_equity + peak) * 100)
    return worst, (worst_pct if starting_equity is not None else None)


def outcome_metrics(
    trades: Iterable[Trade],
    basis: PnlBasis,
    sample: SampleConfig,
    starting_equity: Decimal | None = None,
    group_by: str | None = None,
    group_value: str | None = None,
) -> list[MetricResult]:
    closed = sorted((t for t in trades if t.status is TradeStatus.CLOSED), key=lambda t: (t.exit_at, str(t.trade_id)))
    n = len(closed)
    pnls = [t.pnl(basis) for t in closed]
    wins, losses = [p for p in pnls if p > 0], [p for p in pnls if p < 0]
    total = sum(pnls, ZERO)
    avg_win = sum(wins, ZERO) / len(wins) if wins else None
    avg_loss = sum(losses, ZERO) / len(losses) if losses else None
    warnings = ((LOW_SAMPLE,) if n < sample.low_warning else ()) + ((MISSING_FEES,) if basis is PnlBasis.GROSS else ())

    def make(name: str, value: Decimal | None, unit: str) -> MetricResult:
        return MetricResult(
            name, value, unit, n, MetricStatus.OK if value is not None else MetricStatus.UNAVAILABLE,
            basis=basis, group_by=group_by, group_value=group_value, warnings=warnings)

    def per_trade(value: Decimal) -> Decimal | None:
        return value / n if n else None

    fees = [t.fees for t in closed]
    dd, dd_pct = max_drawdown(pnls, starting_equity) if n else (None, None)
    results = [
        make("trade_count", Decimal(n), "count"),
        make("win_count", Decimal(len(wins)), "count"),
        make("loss_count", Decimal(len(losses)), "count"),
        make("break_even_count", Decimal(n - len(wins) - len(losses)), "count"),
        make("total_pnl", total if n else None, "USD"),
        make("total_gross_pnl", sum((t.gross_pnl for t in closed), ZERO) if n else None, "USD"),
        make("total_fees", sum(fees, ZERO) if n and all(f is not None for f in fees) else None, "USD"),
        make("win_rate", per_trade(Decimal(len(wins) * 100)), "%"),
        make("loss_rate", per_trade(Decimal(len(losses) * 100)), "%"),
        make("average_win", avg_win, "USD"),
        make("average_loss", avg_loss, "USD"),
        make("payoff_ratio", avg_win / abs(avg_loss) if wins and losses else None, "ratio"),
        make("expectancy_per_trade",
             (len(wins) * (avg_win or ZERO) - len(losses) * abs(avg_loss or ZERO)) / n if n else None, "USD"),
        make("max_drawdown", dd, "USD"),
    ]
    if starting_equity is not None:
        results.append(make("max_drawdown_pct", dd_pct, "%"))
    return results


def grouped_metrics(
    trades: Sequence[Trade], basis: PnlBasis, sample: SampleConfig, group_by: str, key: Callable[[Trade], object],
) -> list[MetricResult]:
    groups: dict[str, list[Trade]] = {}
    for t in trades:
        value = key(t)
        if value is not None:
            groups.setdefault(str(value), []).append(t)
    return [m for name in sorted(groups)
            for m in outcome_metrics(groups[name], basis, sample, group_by=group_by, group_value=name)]


def comparable_groups(metrics: Iterable[MetricResult], sample: SampleConfig) -> set[str]:
    """Groups large enough to be compared with each other."""
    return {m.group_value for m in metrics
            if m.metric_name == "trade_count" and m.group_value is not None and m.sample_size >= sample.min_group}


def group_difference_chance(trades: Iterable[Trade], basis: PnlBasis, sample: SampleConfig,
                            groupings: Mapping[str, Callable[[Trade], object]]) -> list[MetricResult]:
    """How often groups differ at least as much in average P&L per trade when chance alone decides which trade belongs to which group, in %.

    For every grouping with at least two comparable groups, the results of their trades are dealt out again at random, many times, to groups of the same sizes.
    The difference is measured as the sum over the groups of n x (average of the group - average of all)^2. The random orders are the same in every run and for
    every grouping, so a result can be repeated.
    """
    closed = [t for t in trades if t.status is TradeStatus.CLOSED]
    pnl = np.array([float(t.pnl(basis)) for t in closed])
    pnl -= pnl.mean() if len(pnl) else 0
    plans = []                                          # Name, the trades in comparable groups, first place of each group, its size, real difference
    for name, key in groupings.items():
        labels = [None if (v := key(t)) is None else str(v) for t in closed]
        sizes = {g: n for g, n in Counter(labels).items() if g is not None and n >= sample.min_group}
        if len(sizes) >= 2:
            chosen = np.array([x in sizes for x in labels])
            counts = np.array(list(sizes.values()))
            real = sum(pnl[[x == g for x in labels]].sum() ** 2 / n for g, n in sizes.items())
            plans.append((name, chosen, np.cumsum([0, *counts[:-1]]), counts, real - 1e-9 * (pnl[chosen] ** 2).sum()))       # Minus what rounding can change
    if not plans:
        return []
    rounds, hits = max(FEWEST_ROUNDS, min(ROUNDS, CELLS // len(closed))), Counter()
    rng, together = np.random.default_rng(SEED), max(1, 1_000_000 // len(closed))
    for start in range(0, rounds, together):
        orders = rng.permuted(np.tile(np.arange(len(closed), dtype=np.int32), (min(together, rounds - start), 1)), axis=1)
        everyone = pnl[orders]
        for name, chosen, first, counts, real in plans:
            dealt = everyone if chosen.all() else pnl[orders[chosen[orders]]].reshape(len(orders), -1)
            hits[name] += int(((np.add.reduceat(dealt, first, axis=1) ** 2 / counts).sum(axis=1) >= real).sum())
    warnings = (MISSING_FEES,) if basis is PnlBasis.GROSS else ()
    return [MetricResult("group_difference_chance", Decimal(str(round(100 * (1 + hits[name]) / (1 + rounds), 4))), "%", int(counts.sum()), basis=basis, group_by=name,
                         warnings=((LOW_SAMPLE,) if counts.sum() < sample.low_warning else ()) + warnings) for name, _, _, counts, _ in plans]
