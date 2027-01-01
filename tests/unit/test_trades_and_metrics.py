import random
from datetime import timedelta
from decimal import Decimal as D
from itertools import combinations

import pytest
from helpers import FIXTURES, fill, utc

from trade_performer.application.column_mapping import apply_mapping, suggest_mapping
from trade_performer.domain.enums import Direction, ExecutionType, ImportProfile, PnlBasis, TradeStatus
from trade_performer.domain.policies.validation import RowRules, validate_row
from trade_performer.domain.services.metrics import (
    choose_basis,
    group_difference_chance,
    max_drawdown,
    outcome_metrics,
)
from trade_performer.domain.services.trade_builder import build_trades, open_position
from trade_performer.infrastructure.ingestion.tabular import read_csv


@pytest.fixture(scope="module")
def gf01():
    table = read_csv((FIXTURES / "gf01_executions.csv").read_bytes())
    s = suggest_mapping(table)
    assert s.profile is ImportProfile.EXECUTION and not s.missing and not s.ambiguous
    rules = RowRules(s.profile, "America/New_York")
    out = []
    for _, row in table.rows:
        executions, errors = validate_row(apply_mapping(row, s.mapping), rules)
        assert not errors
        out += executions
    return build_trades(out).trades


def values(trades, config, **kw):
    return {m.metric_name: m.value for m in outcome_metrics(trades, PnlBasis.NET, config.sample, **kw)}


def test_gf01_trades(gf01):
    assert [(t.symbol, t.direction.value, t.quantity) for t in gf01] == [
        ("TESTA", "LONG", 100), ("TESTA", "LONG", 200), ("TESTB", "SHORT", 150), ("TESTB", "LONG", 50), ("TESTA", "LONG", 100)]
    assert [t.gross_pnl for t in gf01] == [D(100), D(-60), D(180), D(-100), D(2)]
    assert [t.net_pnl for t in gf01] == [D(98), D(-63), D(178), D(-102), D(0)]


def test_gf01_metrics(gf01, config):
    v = values(gf01, config, starting_equity=D(10000))
    assert (v["trade_count"], v["win_rate"], v["loss_rate"], v["break_even_count"]) == (5, 40, 40, 1)
    assert (v["average_win"], v["average_loss"], round(v["payoff_ratio"], 4)) == (138, D("-82.5"), D("1.6727"))
    assert (v["expectancy_per_trade"], v["total_pnl"], v["max_drawdown"]) == (D("22.2"), 111, 102)
    assert round(v["max_drawdown_pct"], 4) == D("0.9987")


def test_expectancy_equals_mean_pnl(gf01, config):
    v = values(gf01, config)
    assert v["expectancy_per_trade"] == v["total_pnl"] / v["trade_count"]


def test_no_trades_is_unavailable_not_zero(config):
    v = values([], config)
    assert v["trade_count"] == 0 and v["win_rate"] is None and v["total_pnl"] is None and v["max_drawdown"] is None


def test_only_wins_has_no_payoff_ratio(gf01, config):
    v = values([gf01[0], gf01[2]], config)
    assert v["payoff_ratio"] is None and v["average_loss"] is None and v["expectancy_per_trade"] == 138


def test_missing_fee_moves_whole_run_to_gross(gf01):
    t = build_trades([fill("X", "BUY", 1, 10, utc(14, 15), None), fill("X", "SELL", 1, 11, utc(14, 16))]).trades
    assert t[0].fees is None and t[0].net_pnl is None and t[0].gross_pnl == 1
    assert choose_basis(gf01) is PnlBasis.NET and choose_basis([*gf01, *t]) is PnlBasis.GROSS


def test_reversal_splits_the_fill_and_its_fee():
    r = build_trades([fill("X", "BUY", 100, 10, utc(14, 15), 1), fill("X", "SELL", 100, 11, utc(14, 16), 1),
                      fill("X", "SELL_SHORT", 50, 11, utc(14, 17), 1), fill("X", "BUY", 80, 10, utc(14, 18), 8)])
    assert [(t.direction, t.status, t.quantity) for t in r.trades] == [
        (Direction.LONG, TradeStatus.CLOSED, 100), (Direction.SHORT, TradeStatus.CLOSED, 50), (Direction.LONG, TradeStatus.OPEN, 30)]
    assert r.trades[1].fees == 1 + 5 and r.trades[2].fees == 3


def test_plain_sell_without_position_is_unmatched():
    r = build_trades([fill("X", "SELL", 10, 10, utc(14, 15))])
    assert not r.trades and r.unmatched_sells[0].quantity == 10


def test_oversized_sell_closes_then_reports_the_rest():
    r = build_trades([fill("X", "BUY", 10, 10, utc(14, 15)), fill("X", "SELL", 15, 11, utc(14, 16))])
    assert r.trades[0].status is TradeStatus.CLOSED and r.unmatched_sells[0].quantity == 5


def test_sell_opens_short_only_when_allowed():
    r = build_trades([fill("X", "SELL", 10, 10, utc(14, 15), sell_may_open_short=True), fill("X", "BUY", 10, 9, utc(14, 16))])
    assert r.trades[0].direction is Direction.SHORT and r.trades[0].gross_pnl == 10


def test_strategies_do_not_close_each_other():
    r = build_trades([fill("X", "BUY", 10, 10, utc(14, 15), strategy_id="A"), fill("X", "SELL", 10, 11, utc(14, 16), strategy_id="B")])
    assert r.trades[0].status is TradeStatus.OPEN and len(r.unmatched_sells) == 1


@pytest.mark.parametrize("kinds,expected", [
    (("ALGO", "ALGO"), "ALGO"), (("MANUAL", "ALGO"), "MIXED"), (("MANUAL", "ALGO", "ALGO"), "MIXED"), (("ALGO", "UNKNOWN"), "UNKNOWN"), (("MANUAL", "ALGO", "UNKNOWN"), "UNKNOWN")])
def test_a_trade_can_be_partly_algorithmic(kinds, expected):
    """One fill of an unknown kind leaves the whole trade unknown."""
    fills = [fill("AAPL", "SELL" if i == len(kinds) - 1 else "BUY", len(kinds) - 1 if i == len(kinds) - 1 else 1, 100, utc(1, 15, i), execution_type=ExecutionType(k))
             for i, k in enumerate(kinds)]
    [trade] = build_trades(fills).trades
    assert trade.status is TradeStatus.CLOSED and trade.execution_type is ExecutionType(expected)


def test_open_position_fifo():
    r = build_trades([fill("X", "BUY", 100, 10, utc(14, 15)), fill("X", "BUY", 100, 12, utc(14, 16)),
                      fill("X", "SELL", 150, 13, utc(14, 17))])
    p = open_position(r.trades[0])
    assert (p.open_quantity, p.open_cost, p.realized_gross) == (50, 600, 350) and p.unrealized(D(14)) == 100


@pytest.mark.parametrize("pnls,expected", [([5, 3], 0), ([-4, 1], 4), ([10, -3, -4, 9, -1], 7)])
def test_drawdown(pnls, expected):
    assert max_drawdown([D(p) for p in pnls])[0] == expected


# ---- can a difference between groups be only chance?
def closed(pnls, labels=None):
    """One trade after the other. The label of a trade is its strategy."""
    out = []
    for i, p in enumerate(pnls):
        kw, start = {"strategy_id": labels and labels[i]}, utc(1, 15) + timedelta(minutes=10 * i)
        out += [fill("X", "BUY", 1, 1000, start, **kw), fill("X", "SELL", 1, D(1000) + D(str(round(p, 2))), start + timedelta(minutes=5), **kw)]
    return sorted(build_trades(out).trades, key=lambda t: t.entry_at)


def chance(trades, config, key=lambda t: t.strategy_id, basis=PnlBasis.NET, **sample):
    return group_difference_chance(trades, basis, config.sample.model_copy(update=sample), {"strategy": key})


def test_the_chance_of_a_difference_can_be_counted_for_a_few_trades(config):
    """Seven trades in groups of three and four: there are 35 ways to deal them out, so the right answer can be counted."""
    pnls, labels = [9, 7, 3, 1, -2, 4, -6], "AAABBBB"
    mean = sum(pnls) / 7

    def difference(group):
        rest = [i for i in range(7) if i not in group]
        return sum(len(g) * (sum(pnls[i] for i in g) / len(g) - mean) ** 2 for g in (group, rest))
    ways = [difference(g) for g in combinations(range(7), 3)]
    exact = 100 * sum(w >= difference((0, 1, 2)) - 1e-9 for w in ways) / len(ways)
    [m] = chance(closed(pnls, labels), config, min_group=3)
    assert 5 < exact < 30 and float(m.value) == pytest.approx(exact, abs=2.5)
    assert (m.metric_name, m.unit, m.group_by, m.group_value, m.sample_size, m.basis) == ("group_difference_chance", "%", "strategy", None, 7, PnlBasis.NET)


def test_a_clear_difference_is_hardly_ever_chance(config):
    rng = random.Random(1)
    labels = ["A", "B"] * 40
    trades = closed([rng.gauss(60 if x == "A" else -60, 40) for x in labels], labels)
    [m] = chance(trades, config)
    assert m.value == D("0.05") and m.warnings == () and [m] == chance(trades, config)       # 1 of 2,001, the smallest possible value, and the same every time


def test_random_groups_are_called_unusual_as_rarely_as_they_should_be(config):
    """Labels that have nothing to do with the results: a value below 5% comes up in about 5% of the cases."""
    rng = random.Random(3)
    trades = closed([rng.gauss(0, 100) for _ in range(90)])
    place, labels = {t.trade_id: i for i, t in enumerate(trades)}, {str(k): rng.choices("ABC", k=90) for k in range(500)}
    found = group_difference_chance(trades, PnlBasis.NET, config.sample.model_copy(update={"min_group": 10}), {
        k: lambda t, own=own: own[place[t.trade_id]] for k, own in labels.items()})
    values = [float(m.value) for m in found]
    assert len(values) == 500 and 0.03 <= sum(v < 5 for v in values) / 500 <= 0.075 and 45 < sum(values) / 500 < 55


def test_only_groups_that_can_be_compared_count(config):
    few = config.sample.min_group - 1
    trades = closed([1, -1, 2, -3] * 30, ["A"] * 40 + ["B"] * 40 + ["C"] * few + [None] * (40 - few))
    [m] = chance(trades, config)
    assert m.sample_size == 80 and chance(trades, config, lambda t: "all") == [] and chance([], config) == []
    [small] = chance(trades, config, min_group=1, low_warning=1000)
    assert small.sample_size == 80 + few and small.warnings == ("LOW_SAMPLE",)
    assert chance(trades, config, basis=PnlBasis.GROSS)[0].warnings == ("MISSING_FEES",)


def test_equal_results_in_all_groups_are_no_difference(config):
    assert [m.value for m in chance(closed([0.1] * 60, ["A", "B"] * 30), config)] == [100]
