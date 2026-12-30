"""What the rules say about one trade: a finding, what is in order, or why a rule could not be applied."""
from datetime import timedelta
from decimal import Decimal as D

import pytest
from helpers import fill, utc

from trade_performer.domain.enums import FindingType, PnlBasis, Regime, Severity
from trade_performer.domain.models import Bar, Fill, RegimeResult
from trade_performer.domain.services.execution_quality import NO_PRICES, AroundFill, BarSeries, assess_trade
from trade_performer.domain.services.findings import (
    FindingContext,
    check_fills,
    check_trade,
    evaluate,
    unmatched_sell,
)
from trade_performer.domain.services.trade_builder import build_trades

IN, OUT = utc(14, 15), utc(14, 16)                      # 10:00 and 11:00 in New York
STOCK = (50.0, 1e9, 200.0)                              # Price, USD traded on a usual day, and its range in bps


def market(low="49.90", high="50.30", close="50.00"):
    """One price a minute, from half an hour before the purchase to an hour after the sale."""
    return BarSeries([Bar(IN + timedelta(minutes=i), D(close), D(high), D(low), D(close), D(1000)) for i in range(-30, 120)])


def trade(clock, bought="50.00", sold="50.01", **extra):
    """100 shares. Each order was sent ten seconds before its fill."""
    def order(side, price, at, **more):
        return fill("X", side, 100, price, at, clock=clock, order_id=side, order_time=at - timedelta(seconds=10), **more)
    return build_trades([order("BUY", bought, IN, **extra), *([order("SELL", sold, OUT)] if sold else [])]).trades[0]


def context(clock, config, x, bars=None, trend=None, model=None, hidden=()):
    quality = assess_trade(x, bars, clock, config, model, model.stock(*STOCK) if model else NO_PRICES)
    regimes = {x.trade_id: RegimeResult("X", x.entry_trade_date, trend)} if trend else {}
    return FindingContext([x], PnlBasis.NET, config, clock, regimes, {"X": bars} if bars else {}, {x.trade_id: quality}, hidden)


def checks(clock, config, x, **market_data):
    return {c.rule: c for c in check_trade(context(clock, config, x, **market_data), x)}


def only(check):
    [found] = check.findings
    return found


# ---- every rule gives an answer
def test_without_prices_each_rule_says_why_it_was_not_applied(clock, config):
    found = checks(clock, config, trade(clock))
    assert {k: c.text for k, c in found.items()} == {
        "Fill prices": "No one-minute market data", "Slippage": "No one-minute market data", "Market trend": "No daily market data",
        "Planned risk/reward": "No planned stop and target are recorded", "Limits": "No limit is set", "Exit": "No market prices after the exit"}
    assert not any(c.done or c.findings for c in found.values())


def test_a_trade_without_anything_unusual_passes_every_rule(clock, config, order_cost):
    limits = config.override({"rules": {"max_loss_per_trade": 40, "max_position_value": 6000, "allowed_sessions": ["REGULAR_OPENING"]}})
    x = trade(clock, "50.00", "50.10", planned_stop_price=D(49), planned_target_price=D(52))

    def bar(i):                                         # Around 50.00 at the purchase and 50.10 at the sale. It moves a little every minute
        close = D(50 if i < 30 else "50.10") + D("0.02") * (1 if i % 2 else -1)
        return Bar(IN + timedelta(minutes=i), close, close + D("0.03"), close - D("0.03"), close, D(1000))
    found = checks(clock, limits, x, bars=BarSeries([bar(i) for i in range(-30, 120)]), trend=Regime.BULLISH, model=order_cost)
    assert all(c.done and c.text and not c.findings for c in found.values()), found
    assert found["Fill prices"].text == "Within the market prices from 30 minutes before to 30 minutes after each fill"
    assert found["Slippage"].text.endswith(" bps") and "within the normal range of " in found["Slippage"].text
    assert found["Market trend"].text == "Bullish on the entry day, in the direction of the trade"
    assert found["Planned risk/reward"].text == "The planned reward is 2.00 times the planned risk, and the minimum is 1.5"
    assert found["Limits"].text == "Within the limits that are set"
    assert found["Exit"].text == "The trade captured 0.10 per share. Within 30 minutes of the exit, the price moved a further 0.05"


@pytest.mark.parametrize("bought,sold,missing", [("50.00", None, "an open trade"), ("50.01", "50.00", "a trade with a loss")])
def test_the_exit_is_only_judged_after_a_gain(clock, config, bought, sold, missing):
    assert "Exit" not in checks(clock, config, trade(clock, bought, sold), bars=market()), missing


@pytest.mark.parametrize("trend,text", [
    (Regime.NEUTRAL, "Neutral on the entry day"), (Regime.BULLISH, "Bullish on the entry day, in the direction of the trade")])
def test_a_trend_that_is_not_against_the_trade(clock, config, trend, text):
    assert checks(clock, config, trade(clock), trend=trend)["Market trend"].text == text


def test_a_trend_against_the_trade(clock, config):
    found = only(checks(clock, config, trade(clock), trend=Regime.BEARISH)["Market trend"])
    assert (found.finding_type, found.severity) == (FindingType.COUNTER_REGIME, Severity.INFO)
    assert found.message == "Long X was opened while the daily trend was bearish. This describes the setup and does not mean the trade was poor."


# ---- a price that the market did not have
def test_a_price_far_from_the_market(clock, config, order_cost):
    x = trade(clock, "10", "50.86")
    found = checks(clock, config, x, bars=market(), model=order_cost)
    one = only(found["Fill prices"])
    assert (one.finding_type, one.severity, one.trade_ids) == (FindingType.OFF_MARKET_PRICE, Severity.WARNING, (x.trade_id,))
    assert one.message == (
        "X: bought at 10.00 on 2026-12-14 at 10:00, 79.96% below the market (49.90 to 50.30); sold at 50.86 on 2026-12-14 at 11:00, 1.11% above the market "
        "(49.90 to 50.30). The price or the time may be wrong. Market prices are from 30 minutes before to 30 minutes after each fill.")
    assert [f["low"] for f in one.evidence["fills"]] == [D("49.90")] * 2
    assert found["Slippage"].text == "It has no meaning while a fill price is outside the market" and not found["Slippage"].done        # One mistake, one finding


def test_market_prices_that_may_not_be_shown_are_not_in_the_message(clock, config):
    message = only(checks(clock, config, trade(clock, "10"), bars=market(), hidden={"X"})["Fill prices"]).message
    assert "79.96% below the market." in message and "49.90" not in message and "50.30" not in message


def test_a_finding_names_the_first_fills_of_an_order_with_many(clock, config):
    x = build_trades([fill("X", "BUY", 10, 60 + i, IN + timedelta(minutes=i), clock=clock) for i in range(5)]).trades[0]
    message = only(checks(clock, config, x, bars=market())["Fill prices"]).message
    assert message.count("bought at") == 3 and "; and 2 more fills. The price or the time may be wrong." in message


@pytest.mark.parametrize("price,spread,off", [
    ("49.90", 0, False), ("50.30", 0, False), ("50.35", 0, False), ("50.36", 0, True), ("49.84", 0, True),          # 10 bps are allowed, as for the timing scores
    ("50.36", 6, False), ("50.36", 5.9, True), ("49.40", 50.2, False), ("49.40", 50, True)])       # Or two spreads, when that is more
def test_how_far_outside_the_market_a_real_fill_can_be(clock, config, price, spread, off):
    x = AroundFill(fill("X", "BUY", 5, price, IN, clock=clock), D("49.90"), D("50.30"), spread_bps=spread)
    assert x.is_off_market(config.timing.range_tolerance_bps) is off


def test_without_market_prices_no_fill_is_off_the_market(clock, config):
    assert not AroundFill(fill("X", "BUY", 5, 10, IN, clock=clock), reason="No one-minute market data").is_off_market(config.timing.range_tolerance_bps)


@pytest.mark.parametrize("at,position", [(utc(14, 14, 30), 0), (utc(14, 17), 150), (utc(14, 13), 0), (utc(14, 21, 30), 0)])
def test_the_limit_follows_the_usual_spread_at_that_time(clock, config, order_cost, at, position):
    """Before and after regular hours, the first minute stands in, because its spread is the widest of the day."""
    stock, x = order_cost.stock(*STOCK), build_trades([fill("X", "BUY", 5, 50, at, clock=clock)]).trades[0]
    bars = BarSeries([Bar(at + timedelta(minutes=i), *(D(50),) * 4, D(100)) for i in range(-15, 15)])
    [around] = assess_trade(x, bars, clock, config, order_cost, stock).fills
    assert around.low == 50 and around.spread_bps == pytest.approx(2 * order_cost.half_spread(stock, position))


# ---- slippage
def test_slippage_above_the_normal_range(clock, config, order_cost):
    x = trade(clock, "50.25", None)
    found = only(checks(clock, config, x, bars=market(), model=order_cost)["Slippage"])
    q = assess_trade(x, market(), clock, config, order_cost, order_cost.stock(*STOCK))
    low, high = (q.expected_cost_bps.value + sign * q.slippage_range_bps.value for sign in (-1, 1))
    assert (found.finding_type, found.severity) == (FindingType.HIGH_SLIPPAGE, Severity.WARNING)
    assert found.message == (f"X: slippage of 50.0 bps is above the normal range of {low:.1f} to {high:.1f} bps for orders like these. "
                             f"They cost {q.excess_cost_usd.value:.2f} USD more than usual.") and 0 < high < 50


def test_slippage_better_than_the_normal_range(clock, config, order_cost):
    check = checks(clock, config, trade(clock, "49.92", None), bars=market(), model=order_cost)["Slippage"]
    assert check.done and not check.findings and check.text.startswith("-16.0 bps, better than the normal range of ")


# ---- a sell without an opening trade
def purchase(clock, at=IN, **extra):
    return build_trades([fill("X", "BUY", 100, 50, at, clock=clock, **{"broker": "B", "strategy_id": "S"} | extra)]).trades[0]


@pytest.mark.parametrize("open_trades,used,expected", [
    ([], 100, "X: this sell has no opening trade, so it has no result. There is no open position in X."),
    ([{"broker": "A"}], 100, "X: this sell has no opening trade, so it has no result. The open position in X has broker A, and this sell has broker B. "
                             "A sell closes a position only when symbol, broker, and strategy are the same."),
    ([{"strategy_id": None}], 100, "X: this sell has no opening trade, so it has no result. The open position in X has no strategy, and this sell has strategy S. "
                                   "A sell closes a position only when symbol, broker, and strategy are the same."),
    ([{"broker": "A", "strategy_id": "T"}, {"at": utc(14, 17)}], 100, "X: this sell has no opening trade, so it has no result. The open position in X was opened later than this sell."),
    ([], 40, "X: 40 of the 100 shares sold have no opening trade, because the position was smaller. There is no open position in X.")])
def test_a_sell_without_a_purchase_says_what_is_the_most_likely_reason(clock, open_trades, used, expected):
    sell = Fill(fill("X", "SELL", 100, 50, OUT, clock=clock, broker="B", strategy_id="S"), D(used))
    other = build_trades([fill("Y", "BUY", 100, 50, IN, clock=clock, broker="B", strategy_id="S")]).trades
    found = unmatched_sell(sell, [*other, *(purchase(clock, **x) for x in open_trades)])
    assert (found.finding_type, found.severity, found.message) == (FindingType.NO_OPENING_TRADE, Severity.WARNING, expected)


def test_only_two_rules_fit_a_sell_without_a_purchase(clock, config):
    x = trade(clock, "10", None)
    first, second = check_fills(context(clock, config, x, bars=market()), x)
    assert (first.rule, second.rule) == ("Fill prices", "Slippage") and only(first).finding_type is FindingType.OFF_MARKET_PRICE


# ---- together
def test_a_run_and_a_single_check_find_the_same(clock, config, order_cost):
    x = trade(clock, "50.25", "50.86", planned_stop_price=D(49), planned_target_price=D(51))
    ctx = context(clock, config, x, bars=market(), trend=Regime.BEARISH, model=order_cost)
    single = [f for c in check_trade(ctx, x) for f in c.findings]
    assert evaluate(ctx)[0] == single and {f.finding_type for f in single} >= {FindingType.OFF_MARKET_PRICE, FindingType.COUNTER_REGIME, FindingType.LOW_RISK_REWARD}


def test_every_text_describes_the_trade_and_not_the_person(clock, config, order_cost):
    said = []
    for bought, sold in (("10", "50.86"), ("50.25", None), ("49.92", "50.05")):
        for data in ({}, {"bars": market(), "model": order_cost, "trend": Regime.BEARISH}, {"bars": market(), "trend": Regime.NEUTRAL}):
            for c in checks(clock, config, trade(clock, bought, sold), **data).values():
                said += [c.text, *(f.message for f in c.findings)]
    words = " ".join(said).lower().split()
    assert len(words) > 200 and not {"you", "your", "greedy", "fear", "revenge", "emotional", "careless", "panic", "mistake"} & set(words)
