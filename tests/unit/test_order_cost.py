"""Expected cost, normal range, and what they say about slippage.

The model in tests/fixtures/order_cost is invented and has round numbers, so the results here are calculated by hand (the sums stand next to them):
  spread        = half of it is 0.6 bps for a stock with more than $485 million a day, 0.9 bps when its daily range is above 245 bps, 5 bps from $8.9 million a day,
                  and 40 bps below. Up to a price of $5 it is 2.5 times as wide
  share paid    = 1/6 + stock (2/6 with half a spread of at most 0.75 bps; otherwise 1/6, or 4/6 for orders above $22,026) + broker (-1/6, 0, or 2/6; the typical
                  one has 0) + type (1/6 market, -1/6 limit)
  cost in bps   = share paid x half of the spread x spread factor of the time
                  + 0.5 x volatility of a day x root of the share of the daily volume, from $100,000 on, and in full from $1 million on
  movement      = a 50th of the daily range in an average minute
  APPLE         = half spread 0.6 bps, so each sixth is 0.1 bps and a market order costs 0.1 + 0.2 + 0 + 0.1 = 0.4 bps. Movement 3 bps
  spread factor = 3 in the first 5 minutes, 1.5 until 10:00, 1.2 until 10:30, then 0.9, from 15:00 on 0.8, from 15:50 on 1
  movement      = 4, 2, 1.2, 0.8, 1, and 1.8 times the average in the same parts of the day (narrow spreads)
  normal range  = expected cost +/- root of (2^2 x sum of the squared movements until the fill + (half spread)^2 + error^2)
  error         = 0.3 + 0.005 x half spread + 0.4 x cost when the broker is not known, see `unsure`. The average over many stocks: 0.05 + 0.001 x half spread + 0.1 x cost
"""
import json
import logging
import math
import random
import shutil
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from helpers import FIXTURES, fill

from trade_performer.application.errors import DataUnavailable
from trade_performer.application.order_costs import stock_figures
from trade_performer.application.use_cases.run_analysis import RunAnalysis
from trade_performer.domain.enums import ExecutionType
from trade_performer.domain.models import Bar
from trade_performer.domain.services.execution_quality import (
    NO_PRICES,
    NO_VOLUME,
    BarSeries,
    assess_trade,
    assess_trades,
    in_one_stock,
    over_stocks,
)
from trade_performer.domain.services.order_cost import (
    FEATURES,
    STOCK_FEATURES,
    OrderToPrice,
    SpreadModel,
    _Trees,
    daily_properties,
    first_day_properties,
)
from trade_performer.domain.services.trade_builder import build_trades
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.models.order_cost_files import FILES, load_order_cost_model

NEW_YORK, EXAMPLE, TRAINED = ZoneInfo("America/New_York"), FIXTURES / "order_cost", ROOT / "data" / "models" / "order_cost"
# Price, USD traded a day, daily range in bps, daily prices
APPLE, TESLA, CHEAP, THIN, NEW = (240, 1.2e10, 150), (300, 3e10, 300), (4, 1e8, 300), (50, 1e6, 600), (25, 1e8, 200, 4)


def at(text, day="2026-12-14"):
    return datetime.fromisoformat(f"{day} {text}").replace(tzinfo=NEW_YORK).astimezone(UTC)


def bar(time, close, day="2026-12-14"):
    return Bar(at(time, day), D(str(close)), D(str(close)), D(str(close)), D(str(close)))


def trade(clock, *fills):
    """Each fill: side, quantity, price, time, time of the order, and anything else about it."""
    [x] = build_trades(fill(f.pop("symbol", "AAPL"), side, quantity, price, at(filled, f.pop("day", "2026-12-14")), clock=clock,
                            order_time=sent and (sent if isinstance(sent, datetime) else at(sent)), order_id=f.pop("order_id", f"{side}{filled}"), **f)
                       for side, quantity, price, filled, sent, f in ((*x[:5], dict(x[5]) if len(x) > 5 else {}) for x in fills)).trades
    return x


def change_json(name, change):
    def apply(folder):
        content = json.loads((folder / name).read_text(encoding="utf-8"))
        change(content)
        (folder / name).write_text(json.dumps(content), encoding="utf-8")
    return apply


def set_in(*path, value):
    def change(content):
        for key in path[:-1]:
            content = content[key]
        content[path[-1]] = value
    return change


@pytest.fixture
def changed(tmp_path):
    """The example with one value replaced: changed("model.json", "cost", "base", value=-0.5)."""
    def load(name, *path, value):
        folder = shutil.copytree(EXAMPLE, tmp_path / "model")
        change_json(name, set_in(*path, value=value))(folder)
        return load_order_cost_model(folder)
    return load


# ---- the trees
def random_tree(rng, leaves, features):
    """Grown by splitting random leaves. The nodes are then numbered at random, because only the first one has a fixed place."""
    nodes = [[-1, 0.0, -1, -1, rng.gauss(0, 1)]]
    for _ in range(leaves - 1):
        i, f = rng.choice([k for k, n in enumerate(nodes) if n[0] == -1]), rng.randrange(len(features))
        nodes[i] = [f, {"broker": rng.randrange(9), "market": 0.5}.get(features[f], round(rng.gauss(0, 1), 1)), len(nodes), len(nodes) + 1, 0.0]
        nodes += [[-1, 0.0, -1, -1, rng.gauss(0, 1)] for _ in range(2)]
    order = [0, *rng.sample(range(1, len(nodes)), len(nodes) - 1)]
    place = {old: new for new, old in enumerate(order)} | {-1: -1}
    return dict(zip(("feature", "threshold", "left", "right", "value"), map(list, zip(*([f, t, place[a], place[b], v] for f, t, a, b, v in (nodes[i] for i in order))))))


def walk(tree, x):
    """The rule as the plan of the file describes it, one step at a time."""
    i = 0
    while tree["feature"][i] != -1:
        i = tree["left" if x[tree["feature"][i]] <= tree["threshold"][i] else "right"][i]
    return tree["value"][i]


@pytest.mark.parametrize("features", [FEATURES, STOCK_FEATURES])
@pytest.mark.parametrize("sizes", [[1], [1, 2, 3, 5], [31] * 20, [63, 64, 65, 129, 2]])
def test_the_fast_trees_give_what_the_rule_of_the_file_gives(sizes, features):
    rng = random.Random(1)
    trees = [random_tree(rng, n, features) for n in sizes]
    x = np.round(np.random.default_rng(2).normal(size=(300, len(features))), 1)         # One decimal, so that many values lie exactly on a threshold
    fast = _Trees({"features": features, "base": 0.25, "trees": trees}, "cost", FEATURES).predict({name: x[:, i] for i, name in enumerate(features)}, range(10))
    of_broker = [np.column_stack([np.full(300, b), x[:, 1:]]) if "broker" in features else x for b in range(10)]
    assert np.allclose(fast, np.array([[0.25 + sum(walk(t, row) for t in trees) for row in rows] for rows in of_broker]).T, atol=1e-12)


def test_the_last_digit_of_a_calculation_does_not_decide_about_a_cost():
    """A value exactly on a threshold belongs to the left side. On another processor the same value can be a tiny bit higher or lower."""
    tree = {"feature": [0, -1, -1], "left": [1, -1, -1], "right": [2, -1, -1], "value": [0, 1, 2]}
    for threshold in (5.123456789, -5.123456789, 1e-3):
        trees = _Trees({"features": ["quote_bps"], "base": 0, "trees": [{**tree, "threshold": [threshold, 0, 0]}]}, "cost", FEATURES)
        near = np.array([np.nextafter(threshold, -np.inf), threshold, np.nextafter(threshold, np.inf), threshold + abs(threshold) * 1e-14, threshold + abs(threshold) * 1e-9])
        assert trees.predict({"quote_bps": near})[:, 0].tolist() == [1, 1, 1, 1, 2]


# ---- a stock is described by its price, its trading volume, and its daily range
@pytest.mark.parametrize("properties,quote,move", [
    (APPLE, 0.6, 3), (TESLA, 0.9, 6), ((25, 1e8, 200), 5, 4), (THIN, 40, 12), (CHEAP, 5 * 2.5, 6),
    ((10, 1e9, 200), 5, 4), ((1, 1e9, 200), 50, 4),                                     # No spread is narrower than one cent: half a cent of 10 and of 1 USD
    ((0.9999, 1e9, 200), 0.6 * 2.5, 4), ((0.25, 1e9, 200), 2, 4)])                      # Below 1 USD the smallest step is a hundredth of a cent
def test_the_spread_and_the_movement_of_a_stock_by_hand(order_cost, properties, quote, move):
    s = order_cost.stock(*properties)
    assert (s.quote_bps, s.move_bps) == (pytest.approx(quote), pytest.approx(move))
    assert (s.price, s.dollar_volume, s.range_bps, s.days) == (*properties, 20)


def test_the_movement_of_a_stock_uses_all_its_properties(changed):
    model = changed("day_pattern.json", "estimate", "move_bps", value={"intercept": 1, "log_price": -0.5, "log_dollar_volume": 0.25, "log_range_bps": 2})
    assert model.stock(4, 10_000, 30).move_bps == pytest.approx(math.e * 4 ** -0.5 * 10_000 ** 0.25 * 30 ** 2)


def test_many_stocks_at_once_and_the_spread_alone(order_cost):
    rows = [(*x, 20) for x in (APPLE, TESLA, CHEAP, THIN)] + [NEW]
    assert order_cost.stocks(rows) == [order_cost.stock(*x) for x in rows] and order_cost.stocks([]) == []
    alone = SpreadModel(json.loads((EXAMPLE / "model.json").read_text(encoding="utf-8")))                # As the training uses it
    assert alone.bps(*np.array(rows).T).tolist() == [x.quote_bps for x in order_cost.stocks(rows)]


def test_a_new_listing_can_have_a_wider_spread_than_an_old_stock_with_the_same_trading(changed):
    """The days since the listing are a property as well. Here the spread is twice as wide with fewer than 5 daily prices, and also on the first day."""
    days = {"feature": [3, -1, -1], "threshold": [4.5, 0, 0], "left": [1, -1, -1], "right": [2, -1, -1], "value": [0, math.log(2), 0]}
    model = changed("model.json", "spread", value={"features": ["price", "log_dollar_volume", "log_range_bps", "days"], "base": math.log(5), "trees": [days]})
    assert [model.stock(25, 1e8, 200, n).quote_bps for n in (0, 1, 4, 5, 20)] == pytest.approx([10, 10, 10, 5, 5])
    assert model.stock(25, 1e8, 200, 4).move_bps == model.stock(25, 1e8, 200).move_bps                    # Only the spread knows the age


def days(n, close=100, height=2, volume=1_000_000, last=date(2026, 12, 11)):
    """Daily prices, the latest one first."""
    return [Bar(datetime(d.year, d.month, d.day, tzinfo=UTC), D(close), D(close) + D(height) / 2, D(close) - D(height) / 2, D(close), None if volume is None else D(volume))
            for d in (last - timedelta(days=i) for i in range(n))]


def test_the_properties_come_from_the_20_daily_prices_before_the_day():
    day = date(2026, 12, 14)
    today, older = days(1, close=900, height=300, last=day), days(5, close=7, last=date(2026, 11, 20))
    assert daily_properties([*today, *days(20), *older], day) == (100_000_000, pytest.approx(200), 20)
    without = days(3, close=500, volume=None, last=date(2026, 12, 13)) + days(2, close=500, volume=0, last=date(2026, 12, 10))
    assert daily_properties([*without, *days(18, last=date(2026, 12, 8))], day) == (100_000_000, pytest.approx(200), 18)                # Without volume they do not count
    # Medians: one day with ten times the volume and the range changes nothing. Of an even number: the middle between two
    assert daily_properties([*days(4), *days(1, height=20, volume=10_000_000, last=date(2026, 12, 7))], day) == (100_000_000, pytest.approx(200), 5)
    assert daily_properties([*days(1), *days(1, height=3, volume=2_000_000, last=date(2026, 12, 10))], day) == (150_000_000, pytest.approx(250), 2)
    assert daily_properties(days(5, height=0), day) == (100_000_000, 10, 5)             # With one trade a day there is no range: 10 bps is the lowest
    assert daily_properties(days(1), day)[2] == 1
    for unusable in ([], today, days(5, volume=None), days(5, volume=0)):
        assert daily_properties(unusable, day) is None


def minutes(first, n, volume=1_000, day="2026-12-14"):
    """One-minute prices: a highest one of 101, a lowest one of 99, and otherwise 100."""
    prices = [100, 101, 99, *[100] * (n - 3)]
    return [Bar(at(first, day) + timedelta(minutes=i), D(100), D(p), D(p), D(p), None if volume is None else D(volume)) for i, p in enumerate(prices)]


def test_the_first_day_of_trading_counts_as_far_as_it_has_gone():
    """Trading starts at 11:00. Until 11:39 there are 39 prices of 100 USD with 1,000 shares each, a highest one of 101, and a lowest one of 99."""
    opened, start = at("09:30"), minutes("11:00", 45)
    assert first_day_properties(start, opened, at("11:39")) == (3_900_000, pytest.approx(200), 0)
    earlier = minutes("09:00", 5)                                                       # Before the regular open
    assert first_day_properties([*earlier, *start], opened, at("11:39")) == first_day_properties(start, opened, at("11:39"))
    assert first_day_properties(start, opened, at("11:39:59"))[0] == 3_900_000 and first_day_properties(start, opened, at("11:40"))[0] == 4_000_000      # A minute counts when it is over
    assert first_day_properties(start, opened, at("11:09:59")) is None and first_day_properties(start, opened, at("11:10")) is not None      # Nine and ten prices
    assert first_day_properties(minutes("11:00", 45, volume=None), opened, at("11:39")) is None
    quiet = [bar(f"11:{m}", 100) for m in range(10, 30)]
    assert first_day_properties([Bar(*(getattr(b, k) for k in ("start", "open", "high", "low", "close")), D(1)) for b in quiet], opened, at("11:39"))[1] == 10       # The lowest range


# ---- the cost of an order
def unsure(half_spread, cost):
    """By how much the expected cost can be wrong, when the broker is not known. Both figures are those of the time of the order."""
    return 0.3 + 0.005 * half_spread + 0.4 * cost


@pytest.mark.parametrize("stock,value,expected,options", [
    (APPLE, 24_000, 0.1 + 0.2 + 0 + 0.1, {}),
    (APPLE, 24_000, 0.1 + 0.2 + 0 - 0.1, {"market": False}),
    (APPLE, 24_000, 0.4 * 3, {"position": 1}), (APPLE, 24_000, 0.4 * 0.9, {"position": 180}),                  # The same order at 9:31 and at 12:30
    (APPLE, 24_000, 0.4 * 0.8, {"position": 360}), (APPLE, 24_000, 0.4, {"position": 389}),
    (APPLE, 24_000, 0.4 - 0.1, {"broker": "Northwind Securities LLC"}), (APPLE, 24_000, 0.4 + 0.2, {"broker": "JUNIPER HILL"}),
    (APPLE, 24_000, 0.4, {"broker": "My Broker"}),
    (TESLA, 9_000, 0.9 * 3 / 6, {}), (TESLA, 30_000, 0.9 * 6 / 6, {}), (THIN, 9_000, 40 * 3 / 6, {}), (THIN, 9_000, 40 * 1 / 6, {"market": False}),
    (CHEAP, 9_000, 12.5 * 3 / 6 * 1.5, {"position": 0}), (THIN, 9_000, 40 * 3 / 6 * 3, {"position": 0})])         # A spread of one cent widens less at the open
def test_the_expected_cost_by_hand(order_cost, stock, value, expected, options):
    stock = order_cost.stock(*stock)
    assert order_cost.expected_cost(stock, value, value / stock.price, **options).bps == pytest.approx(expected)


PROPERTIES = {"broker": 9, "quote_bps": 5, "price": 25, "log_dollar_volume": math.log(1e8), "log_range_bps": math.log(200), "log_value": math.log(5_000),
              "log_shares": math.log(160), "log_share_of_volume": math.log(5_000 / 1e8), "market": 1}


@pytest.mark.parametrize("above", [1e-6, -1e-6])
def test_each_property_reaches_the_trees_with_its_right_value(changed, above):
    """A tree for each property, with a threshold just above or just below the right value. Each adds another power of two, so the sum says which ones were too high.
    Half of the spread is 5 bps, and the sum is multiplied by it."""
    trees = [{"feature": [i, -1, -1], "threshold": [value + above, 0, 0], "left": [1, -1, -1], "right": [2, -1, -1], "value": [0, 0, 2 ** i]}
             for i, value in enumerate(PROPERTIES.values())]
    model = changed("model.json", "cost", value={"unit": "half spread", "features": list(PROPERTIES), "base": 0, "trees": trees})
    cost = model.expected_cost(model.stock(25, 1e8, 200), 5_000, 160, broker="Juniper Hill").bps
    assert set(PROPERTIES) == set(FEATURES) and cost == pytest.approx(0 if above > 0 else 5 * (2 ** 9 - 1))


@pytest.mark.parametrize("value,moved", [
    (100_000, 0), (100_000 * math.sqrt(10), 0.5 * 0.5 * 100 * math.sqrt(100_000 * math.sqrt(10) / 1.2e10)),    # Half of the effect, halfway in logs
    (1_000_000, 0.5 * 100 * math.sqrt(1 / 12_000)), (1_200_000, 0.5 * 100 * 0.01), (4_800_000, 0.5 * 100 * 0.02)])          # Four times the value, twice the effect
def test_a_large_order_moves_the_price(order_cost, value, moved):
    """The daily range of 166.5 bps is a volatility of 100 bps. An order of $1.2 million is a 10,000th of the daily volume, and the root of that is 0.01."""
    stock = order_cost.stock(240, 1.2e10, 166.5)
    for position, factor in ((None, 1), (0, 3)):                                        # A wider spread at the open does not change this part
        e = order_cost.expected_cost(stock, value, value / 240, position=position)
        assert e.bps == pytest.approx(0.4 * factor + moved) and e.error_bps == pytest.approx(unsure(0.6 * factor, e.bps))
        assert (e.lowest_bps, e.highest_bps) == (pytest.approx(0.3 * factor + moved), pytest.approx(0.6 * factor + moved))


def test_a_cost_below_zero_does_not_get_better_when_the_spread_is_wider(changed):
    model = changed("model.json", "cost", "base", value=-2.5 / 6)                       # The brokers have -0.5, 0.5, and 2.5 sixths of 0.6 bps
    e = model.expected_cost(model.stock(*APPLE), 24_000, 100, position=0)
    assert (e.lowest_bps, e.bps, e.highest_bps) == (pytest.approx(-0.05), pytest.approx(0.05 * 3), pytest.approx(0.25 * 3))
    own = model.expected_cost(model.stock(*APPLE), 24_000, 100, position=0, broker="Northwind")
    assert own.bps == pytest.approx(-0.05) and own.error_bps == pytest.approx(0.2 + 0.005 * 0.6 * 3)          # A cost below 0 does not make it more certain


@pytest.mark.parametrize("broker,days,kind", [("Northwind", 20, "known"), (None, 20, "unknown"), ("Northwind", 4, "new"), (None, 4, "new")])
def test_the_uncertainty_follows_the_spread_at_that_time_and_the_cost(changed, broker, days, kind):
    model = changed("model.json", "error_90", kind, value={"bps": 0.1, "of_spread": 0.5, "of_cost": 2})
    for position, factor in ((None, 1), (0, 3), (180, 0.9)):
        e = model.expected_cost(model.stock(*APPLE, days), 24_000, 100, broker=broker, position=position)
        assert e.error_bps == pytest.approx(0.1 + 0.5 * 0.6 * factor + 2 * (0.3 if broker else 0.4) * factor)


def test_what_else_is_known_about_an_expected_cost(order_cost):
    apple, thin, new = (order_cost.stock(*x) for x in (APPLE, THIN, NEW))
    typical, own, large, part, new_, new_too = order_cost.expected_costs([
        OrderToPrice(apple, 24_000, 100), OrderToPrice(apple, 24_000, 100, broker="Northwind"), OrderToPrice(apple, 2_000_001, 8_333),
        OrderToPrice(thin, 10_001, 200), OrderToPrice(new, 9_000, 360), OrderToPrice(new, 9_000, 360, broker="Northwind")])
    assert (typical.broker, typical.lowest_bps, typical.highest_bps) == (None, pytest.approx(0.3), pytest.approx(0.6))
    assert own.broker == "Northwind" and typical.error_bps == pytest.approx(unsure(0.6, 0.4)) and own.error_bps == pytest.approx(0.2 + 0.005 * 0.6 + 0.3 * 0.3)
    assert [x.unusual_size for x in (typical, own, large, part, new_)] == [False, False, True, True, False]      # Above $2 million, or 1% of $1 million a day
    assert not order_cost.expected_cost(thin, 10_000, 200).unusual_size and not order_cost.expected_cost(apple, 2_000_000, 8_333).unusual_size
    assert new_.new_stock and not typical.new_stock
    assert new_.error_bps == pytest.approx(0.3 + 0.005 * 5 + 0.6 * 5 * 3 / 6) and new_too.error_bps == pytest.approx(0.3 + 0.005 * 5 + 0.6 * 5 * 2 / 6)
    assert not order_cost.expected_cost(order_cost.stock(*NEW[:3], 5), 9_000, 360).new_stock
    assert order_cost.expected_costs([]) == [] and order_cost.basis == "ten US brokers, August to October 2026"


@pytest.mark.parametrize("text,name", [
    ("northwind", "Northwind"), ("Blue Harbor (IRA)", "Blue Harbor"), ("Northwinds", None), ("Blue", None), ("Northwind via Blue Harbor", None), ("", None), (None, None)])
def test_a_broker_is_recognized_only_when_the_name_is_certain(order_cost, text, name):
    assert order_cost.expected_cost(order_cost.stock(*APPLE), 1_000, 4, broker=text).broker == name


def test_a_name_that_is_a_common_word_counts_only_alone(changed):
    model = changed("model.json", "brokers", "EX1", value={"name": "Harbor", "names": ["harbor.com"], "number": 1})
    names = [model.expected_cost(model.stock(*APPLE), 1_000, 4, broker=b).broker for b in ("Harbor", " harbor ", "Harbor.com", "Harbor Bank", "Pearl Harbor")]
    assert names == ["Harbor", "Harbor", "Harbor", None, None]


def test_six_months_around_the_reports_count_as_the_same_period(order_cost):
    days = [date(2026, 1, 31), date(2026, 2, 1), date(2026, 12, 14), date(2027, 4, 30), date(2027, 5, 1)]
    assert [order_cost.is_other_period(d) for d in days] == [True, False, False, False, True]


# ---- the time of day
@pytest.mark.parametrize("day,time,position", [
    ("2026-12-14", "09:29:59", None), ("2026-12-14", "09:30:00", 0), ("2026-12-14", "09:31:59", 1), ("2026-12-14", "12:30:00", 180),
    ("2026-12-14", "14:59:59", 329), ("2026-12-14", "15:00:00", 330), ("2026-12-14", "15:59:59", 389), ("2026-12-14", "16:00:00", None),
    ("2026-11-27", "09:31:00", 1), ("2026-11-27", "11:59:00", 149), ("2026-11-27", "12:00:00", 330), ("2026-11-27", "12:59:00", 389),     # Closes at 13:00
    ("2026-11-27", "13:00:00", None), ("2026-12-24", "12:59:59", 389), ("2026-12-24", "13:00:00", None), ("2026-12-12", "12:00:00", None),
    ("2026-12-25", "12:00:00", None), ("2026-07-06", "09:31:00", 1)])
def test_position_in_the_day(clock, day, time, position):
    assert clock.position(at(time, day)) == position


# ---- one order, a trade, several trades
def half_width(*squares, error):
    return math.sqrt(sum(squares) + error ** 2)


ENTRY = ("BUY", 100, "240.06", "12:30:24", "12:30:20")                                  # Reference: the minute that ended at 12:30:00, so the price had 0.4 minutes
EXIT = ("SELL", 100, "240.952", "15:30:30", "15:30:10")                                 # 0.5 minutes
PRICES = BarSeries([bar("12:29", 240), bar("15:29", 241)])
ENTRY_RANDOM, EXIT_RANDOM = 4 * (3 * 0.8) ** 2 * 0.4 + (0.6 * 0.9) ** 2, 4 * 3 ** 2 * 0.5 + (0.6 * 0.8) ** 2
ENTRY_ERROR, EXIT_ERROR = unsure(0.6 * 0.9, 0.36), unsure(0.6 * 0.8, 0.32)


@pytest.fixture
def assess(clock, config, order_cost):
    """The measures of a trade with the example model. The stock is APPLE unless another one is given."""
    return lambda x, prices=PRICES, stock=APPLE: assess_trade(x, prices, clock, config, order_cost, stock if isinstance(stock, str) else order_cost.stock(*stock))


def test_one_order_by_hand(clock, assess):
    q = assess(trade(clock, ENTRY))
    assert q.slippage_bps.value == D("2.5") and q.expected_cost_bps.value == D("0.36") and q.expected_cost_bps.warnings == ()
    width = half_width(ENTRY_RANDOM, error=ENTRY_ERROR)                                 # 3.116
    assert float(q.slippage_range_bps.value) == pytest.approx(width, abs=1e-6)
    assert q.excess_slippage_bps.value == D("2.14") and q.excess_slippage_bps.warnings == ("WITHIN_NORMAL",)
    assert q.excess_cost_usd.value == D("2.14") / 10_000 * D(24_006)
    assert float(q.slippage_score.value) == pytest.approx(100 * (1 - 2.14 / (2 * width)), abs=1e-4) and q.slippage_score.warnings == ()


def test_a_trade_by_hand(clock, assess):
    q = assess(trade(clock, ENTRY, EXIT))
    entry, exit_ = 24_006.0, 24_095.2                                                   # What each order was worth
    both, slippage = entry + exit_, (0.06 / 240 * 1e4, 0.048 / 241 * 1e4)
    cost = (0.36 * entry + 0.32 * exit_) / both
    excess = (slippage[0] * entry + slippage[1] * exit_) / both - cost
    assert float(q.expected_cost_bps.value) == pytest.approx(cost, abs=1e-6) and float(q.excess_slippage_bps.value) == pytest.approx(excess, abs=1e-6)
    # The movement of two orders partly evens out: squares are added. A wrong expected cost would be wrong for both: plain average.
    assert float(q.slippage_range_bps.value) == pytest.approx(half_width(
        ENTRY_RANDOM * (entry / both) ** 2, EXIT_RANDOM * (exit_ / both) ** 2, error=(ENTRY_ERROR * entry + EXIT_ERROR * exit_) / both), abs=1e-6)
    assert float(q.excess_cost_usd.value) == pytest.approx(excess / 1e4 * both, abs=1e-4)
    assert q.slippage_bps.value == pytest.approx(q.expected_cost_bps.value + q.excess_slippage_bps.value)


def common(half_spread, cost):
    """What stays wrong with an average cost, however many stocks it covers."""
    return 0.05 + 0.001 * half_spread + 0.1 * cost


@pytest.mark.parametrize("symbols,error", [
    ("A", ENTRY_ERROR), ("AA", ENTRY_ERROR), ("AAAA", ENTRY_ERROR), ("A" * 10_000, ENTRY_ERROR),                # Trades in one stock are all wrong by the same amount
    ("AB", math.hypot(ENTRY_ERROR / math.sqrt(2), common(0.54, 0.36))), ("ABCD", math.hypot(ENTRY_ERROR / 2, common(0.54, 0.36))),
    ("AAAB", math.hypot(0.75 * ENTRY_ERROR, 0.25 * ENTRY_ERROR, common(0.54, 0.36))),
    (range(10_000), math.hypot(ENTRY_ERROR / 100, common(0.54, 0.36)))])
def test_a_wrong_expected_cost_evens_out_over_different_stocks_only(clock, assess, order_cost, symbols, error):
    """The movement of the price evens out over all trades, whatever their stock. So a range over many stocks is narrow, but never narrower than the common error."""
    one = assess(trade(clock, ENTRY)).normal
    group = over_stocks([(s, one, 24_006.0) for s in symbols], order_cost)
    assert float(group.half_width) == pytest.approx(half_width(ENTRY_RANDOM / len(symbols), error=error), abs=1e-6) and group.cost == pytest.approx(0.36)
    assert group.error >= common(0.54, 0.36)


def test_trades_count_with_their_value_in_the_range_of_a_group(clock, assess, order_cost):
    """$60,000 at 12:30 and $20,000 at 15:30 in one stock, and $20,000 at 15:30 in another one."""
    noon, late = (assess(trade(clock, ("BUY", *x[1:]))).normal for x in (ENTRY, EXIT))
    group = over_stocks([("A", noon, 60_000), ("B", late, 20_000), ("A", late, 20_000)], order_cost)
    cost, half_spread = 0.6 * 0.36 + 0.4 * 0.32, 0.6 * 0.54 + 0.4 * 0.48
    assert (group.cost, group.half_spread) == (pytest.approx(cost), pytest.approx(half_spread))
    assert group.random == pytest.approx(math.sqrt(0.36 * ENTRY_RANDOM + 2 * 0.04 * EXIT_RANDOM))
    assert group.error == pytest.approx(math.hypot(0.6 * ENTRY_ERROR + 0.2 * EXIT_ERROR, 0.2 * EXIT_ERROR, common(half_spread, cost)))
    assert in_one_stock([(noon, 60_000), (late, 40_000)]).error == pytest.approx(0.6 * ENTRY_ERROR + 0.4 * EXIT_ERROR)


def test_one_stock_is_never_more_certain_than_many(clock, assess, changed):
    one = assess(trade(clock, ENTRY)).normal
    model = changed("model.json", "error_90", "average", value={"bps": 0.4, "of_spread": 0.5, "of_cost": 1})
    assert one.error < over_stocks([("A", one, 1.0)], model).error == pytest.approx(0.4 + 0.5 * 0.54 + 0.36)


def test_a_run_knows_which_trades_are_in_the_same_stock(clock, config, order_cost):
    """Two brokers with two equal trades each: one traded the same stock twice, the other one two stocks."""
    trades = [trade(clock, *((*x, {"symbol": symbol, "broker": broker}) for x in (ENTRY, EXIT))) for broker, symbol in (("Same", "X"), ("Same", "X"), ("Two", "X"), ("Two", "Y"))]
    quality = assess_trades(trades, {"X": PRICES, "Y": PRICES}, clock, config, order_cost, {x.trade_id: order_cost.stock(*APPLE) for x in trades})
    metrics = RunAnalysis(None, None, None, clock, config, order_cost)._quality_metrics(trades, quality, config)
    width = {x.group_value: float(x.value) for x in metrics if x.metric_name == "slippage_range_bps" and x.group_by in (None, "broker")}
    normal = quality[trades[0].trade_id].normal
    everywhere = common(normal.half_spread, normal.cost)
    assert width["Same"] == pytest.approx(math.hypot(normal.random / math.sqrt(2), normal.error), abs=1e-6)
    assert width["Two"] == pytest.approx(math.hypot(normal.random / math.sqrt(2), normal.error / math.sqrt(2), everywhere), abs=1e-6) and width["Two"] < width["Same"]
    assert width[None] == pytest.approx(math.hypot(normal.random / 2, 0.75 * normal.error, 0.25 * normal.error, everywhere), abs=1e-6)


def test_the_same_slippage_is_normal_at_the_open_and_too_much_at_noon(clock, assess):
    prices = BarSeries([bar("09:30", 240), bar("12:29", 240)])
    opening, noon = (assess(trade(clock, ("BUY", 100, "240.192", f"{hour}:24", f"{hour}:20")), prices) for hour in ("09:31", "12:30"))
    assert opening.slippage_bps.value == noon.slippage_bps.value == 8
    assert opening.expected_cost_bps.value == D("1.2") and noon.expected_cost_bps.value == D("0.36")
    assert float(opening.slippage_range_bps.value) == pytest.approx(half_width(4 * 12 ** 2 * 0.4, 1.8 ** 2, error=unsure(1.8, 1.2)), abs=1e-6)      # 15.3 instead of 3.1
    assert opening.excess_slippage_bps.warnings == ("WITHIN_NORMAL",) and noon.excess_slippage_bps.warnings == ("ABOVE_NORMAL",)
    assert opening.slippage_score.value > 75 and noon.slippage_score.value == 0


def test_a_fill_that_is_much_better_than_expected(clock, assess):
    q = assess(trade(clock, ("BUY", 100, "239.88", *ENTRY[3:])))
    assert q.slippage_bps.value == -5 and q.excess_slippage_bps.warnings == ("BELOW_NORMAL",) and q.excess_cost_usd.value < 0 and q.slippage_score.value == 100


def test_an_algorithm_with_fills_over_time(clock, assess):
    """The movement is added up minute by minute: 1.2 x 3 bps until 10:30, then 0.8 x 3 bps. The first part of the order was exposed for 8 minutes, the rest for 30."""
    algo = {"execution_type": ExecutionType.ALGO, "order_id": "1"}
    q = assess(trade(clock, ("BUY", 60, "240", "10:50:00", "10:20:00", algo), ("BUY", 40, "240", "10:28:00", "10:20:00", algo)), BarSeries([bar("10:19", 240)]))
    first, last = 8 * 3.6 ** 2, 10 * 3.6 ** 2 + 20 * 2.4 ** 2
    variance = 0.4 ** 2 * first + 2 * 0.4 * 0.6 * first + 0.6 ** 2 * last                # The sum over all pairs of fills
    assert q.expected_cost_bps.value == D("0.48") and q.expected_cost_bps.warnings == ("ALGO_ORDER",)          # One market order of $24,000 at the first fill
    assert float(q.slippage_range_bps.value) == pytest.approx(half_width(4 * variance, (0.6 * 1.2) ** 2, error=unsure(0.6 * 1.2, 0.48)), abs=1e-6)
    assert q.excess_slippage_bps.warnings == ("ALGO_ORDER", "WITHIN_NORMAL")


@pytest.mark.parametrize("step,gap_root", [(1, 1), (3, math.sqrt(3))])
def test_an_hour_with_large_movements_widens_the_range(clock, assess, step, gap_root):
    """The price jumps by 0.1% from bar to bar, the usual movement is 3 bps: the range uses the geometric mean of both. Minutes without trades count as well."""
    start = at("12:00")
    prices = BarSeries([Bar(start + timedelta(minutes=i), *(D("240.24") if i // step % 2 else D(240),) * 4) for i in range(0, 61, step)])
    local = math.log(240.24 / 240) * 1e4 / gap_root / 0.8                               # As in an average minute of the day
    since = 0.4 if step == 1 else 2.4                                                   # The last price before 12:30:20 is that of 12:29 or of 12:27
    assert float(assess(trade(clock, ENTRY), prices).slippage_range_bps.value) == pytest.approx(
        half_width(4 * (math.sqrt(3 * local) * 0.8) ** 2 * since, 0.54 ** 2, error=ENTRY_ERROR), abs=1e-5)


def test_too_few_or_too_distant_prices_say_nothing_about_the_hour(clock, assess):
    def width(prices):
        return assess(trade(clock, ENTRY), BarSeries(prices)).slippage_range_bps.value
    usual = width([bar("12:29", 240)])
    assert width([bar(f"12:{m}", 240 + m % 2) for m in range(20, 30)]) == usual          # Ten prices, nine changes
    assert width([bar("12:29", 240)] + [bar(f"{11 + m // 60}:{m % 60:02d}", 240 + m % 4) for m in range(61, 120, 6)]) == usual
    assert width([bar(f"12:{m}", 240 + m % 2) for m in range(19, 30)]) > 2 * usual


@pytest.mark.parametrize("short_day", ["2026-11-27", "2026-12-24"])
def test_a_short_day_has_its_busy_close_at_noon(clock, assess, short_day):
    def cost(day):
        return assess(trade(clock, ("BUY", 100, "240", "12:45:24", at("12:45:20", day), {"day": day})), BarSeries([bar("12:44", 240, day)]))
    short, full = cost(short_day), cost("2026-12-14")
    assert (short.expected_cost_bps.value, full.expected_cost_bps.value) == (D("0.32"), D("0.36"))
    assert float(short.slippage_range_bps.value) == pytest.approx(half_width(4 * 3 ** 2 * 0.4, 0.48 ** 2, error=unsure(0.48, 0.32)), abs=1e-6)


def test_a_part_of_one_share(clock, assess):
    whole, part = (assess(trade(clock, ("BUY", quantity, *ENTRY[2:]))) for quantity in (100, "0.004"))
    assert all(getattr(part, m).value == getattr(whole, m).value for m in ("slippage_bps", "expected_cost_bps", "slippage_range_bps", "excess_slippage_bps", "slippage_score"))
    assert part.excess_cost_usd.value == D("2.14") / 10_000 * D("0.004") * D("240.06") and part.excess_slippage_bps.warnings == ("WITHIN_NORMAL",)


def test_a_stock_below_one_dollar(clock, assess):
    """Half of the spread is 5 x 2.5 = 12.5 bps, so the whole spread is 0.06 cents: it widens like the spreads of one cent."""
    x = trade(clock, ("BUY", 10_000, "0.2502", "09:31:24", "09:31:20", {"symbol": "PENNY"}))
    q = assess(x, BarSeries([bar("09:30", "0.25")]), (0.25, 1e8, 200))
    assert q.slippage_bps.value == 8 and q.expected_cost_bps.value == D("9.375")         # Half of the 12.5 bps, times 1.5
    assert float(q.slippage_range_bps.value) == pytest.approx(half_width(4 * (4 * 5) ** 2 * 0.4, (12.5 * 1.5) ** 2, error=unsure(12.5 * 1.5, 9.375)), abs=1e-6)
    assert q.excess_cost_usd.value == D("-1.375") / 10_000 * D(2_502)


def test_the_orders_of_many_trades_are_priced_like_single_ones(clock, config, order_cost):
    trades = [trade(clock, ENTRY, EXIT), trade(clock, ("BUY", 10, "300", "12:30:24", "12:30:20", {"symbol": "TSLA", "broker": "Falcon Ridge"})),
              trade(clock, ("BUY", 10, "300", "17:30:24", "17:30:20", {"symbol": "TSLA"})), trade(clock, ("BUY", 10, "240", "15:31:00", "15:30:50"))]
    bars, stocks = {"AAPL": PRICES}, {x.trade_id: order_cost.stock(*(APPLE if x.symbol == "AAPL" else TESLA)) for x in trades}
    all_at_once = assess_trades(trades, bars, clock, config, order_cost, stocks)
    assert all_at_once == {x.trade_id: assess_trade(x, bars.get(x.symbol), clock, config, order_cost, stocks[x.trade_id]) for x in trades}
    assert [all_at_once[x.trade_id].expected_cost_bps.value is not None for x in trades] == [True, True, False, True]


# ---- when there is no expected cost, or only a part of the figures
MEASURES = ("expected_cost_bps", "slippage_range_bps", "excess_slippage_bps", "excess_cost_usd")


@pytest.mark.parametrize("reason,order", [
    ("The limit order waited for its price", ("BUY", 100, "239", "12:30:24", "12:30:20", {"limit_price": D(239)})),
    ("The limit order waited for its price", ("BUY", 100, "240", "12:30:24", "12:30:20", {"limit_price": D("240.0129")})),         # Half of the spread is 0.54 bps at noon
    ("The limit order waited for its price", ("SELL_SHORT", 100, "241", "12:30:24", "12:30:20", {"limit_price": D(241)})),
    ("No market bar in the 5 minutes before the order", ("BUY", 100, "240", "13:30:24", "13:30:20", {"limit_price": D(250)})),
    ("waited more than 5 minutes for its first fill", ("BUY", 100, "240", "12:35:21", "12:30:20")),
    ("The order type waits for a price or a time", ("BUY", 100, "240", "12:30:24", "12:30:20", {"waits": True})),
    ("The order waited for the market to open", ("BUY", 100, "240", "09:30:02", "09:15:00")),
    ("filled outside regular trading hours", ("BUY", 100, "240", "16:00:02", "15:59:58")),
    ("filled outside regular trading hours", ("BUY", 100, "240", "08:30:02", "08:30:00")),
    ("worked on more than one day", ("BUY", 100, "240", "12:30:24", at("12:00", "2026-12-11"), {"execution_type": ExecutionType.ALGO}))])
def test_orders_that_were_not_immediate_have_no_expected_cost(clock, assess, reason, order):
    q = assess(trade(clock, order))
    assert q.expected_cost_bps.value is None and reason in q.expected_cost_bps.reason and q.expected_cost_bps.reason == q.slippage_range_bps.reason
    assert q.excess_slippage_bps.value is None and q.excess_cost_usd.value is None and q.excess_slippage_bps.reason and q.normal is None
    assert q.slippage_score.value is None or q.slippage_score.warnings == ("FIXED_SCALE",)


def test_a_limit_order_that_could_be_filled_at_once_is_a_cheaper_kind_of_order(clock, assess):
    for side, limit in (("BUY", "240.013"), ("SELL_SHORT", "239.987")):                  # 0.542 bps from the price, half of the spread is 0.54 bps
        assert assess(trade(clock, (side, 100, "240", *ENTRY[3:], {"limit_price": D(limit)}))).expected_cost_bps.value == D("0.18")            # 0.2 x 0.9


def test_one_order_without_expected_cost_leaves_out_the_whole_trade(clock, assess):
    q = assess(trade(clock, ENTRY, (*EXIT, {"limit_price": D(241)})))
    assert q.slippage_bps.value is not None and all(getattr(q, m).value is None and "waited for its price" in getattr(q, m).reason for m in MEASURES)
    assert q.slippage_score.warnings == ("FIXED_SCALE",) and q.slippage_score.value == 100 * (1 - q.slippage_bps.value / 25)


def test_without_an_order_time_the_expected_cost_is_known_but_not_the_difference(clock, assess):
    q = assess(trade(clock, (*ENTRY[:4], None)))
    assert q.expected_cost_bps.value == D("0.36") and q.normal is None                  # Nothing to compare, so it does not count for a run
    assert float(q.slippage_range_bps.value) == pytest.approx(half_width(4 * 2.4 ** 2 * 0.5, 0.54 ** 2, error=ENTRY_ERROR), abs=1e-6)     # From 30 seconds before the fill
    assert all(m.value is None and m.reason == "The source has no order time" for m in (q.slippage_bps, q.excess_slippage_bps, q.excess_cost_usd, q.slippage_score))


def test_without_prices_or_without_figures_for_the_stock(clock, config, order_cost, assess):
    x = trade(clock, ENTRY)
    no_prices = assess(x, None)
    assert no_prices.expected_cost_bps.value == D("0.36") and no_prices.excess_slippage_bps.reason == "No one-minute market data"
    for q, reason in ((assess(x, stock=NO_VOLUME), NO_VOLUME), (assess_trade(x, PRICES, clock, config, order_cost), NO_PRICES)):
        assert {getattr(q, m).reason for m in MEASURES} == {reason} and q.slippage_score.warnings == ("FIXED_SCALE",)


def test_without_the_model_everything_else_works_as_before(clock, config):
    q = assess_trade(trade(clock, ENTRY, EXIT), PRICES, clock, config)
    assert q.slippage_score.value == 100 * (1 - q.slippage_bps.value / 25) and q.slippage_score.warnings == ("FIXED_SCALE",)
    assert {getattr(q, m).reason for m in MEASURES} == {"The order cost model is not installed"}


@pytest.mark.parametrize("excess,score", [(-3, 100), (0, 100), (0.5, 75), (1, 50), (2, 0), (9, 0)])
def test_the_slippage_score_follows_the_normal_range(clock, assess, excess, score):
    """100 at the expected cost, 50 at the edge of the normal range, 0 at twice that distance."""
    width = half_width(ENTRY_RANDOM, error=ENTRY_ERROR)
    price = D(str(round(240 * (1 + (0.36 + excess * width) / 10_000), 8)))
    assert float(assess(trade(clock, ("BUY", 100, price, *ENTRY[3:]))).slippage_score.value) == pytest.approx(score, abs=1e-3)


# ---- notes on the result
def test_notes_say_what_makes_an_expected_cost_less_certain(clock, assess):
    def notes(quantity, price, stock=APPLE, day="2026-12-14"):
        return assess(trade(clock, ("BUY", quantity, price, "12:30:24", at("12:30:20", day), {"day": day})), BarSeries([bar("12:29", price, day)]), stock)
    assert notes(100, 25, NEW).expected_cost_bps.warnings == ("NEW_STOCK",)
    assert notes(10_000, 240).slippage_range_bps.warnings == notes(300, 50, THIN).slippage_range_bps.warnings == ("LARGE_ORDER",)
    old = notes(100, 240, day="2025-01-14")
    assert old.expected_cost_bps.warnings == ("OTHER_PERIOD",) and old.excess_slippage_bps.warnings == ("OTHER_PERIOD", "WITHIN_NORMAL")


# ---- the properties of any symbol, from the router
def router_with(daily=(), first_day=()):
    asked = []

    def answer(kind, bars):
        def ask(*request):
            asked.append((kind, *request))
            if not bars:
                raise DataUnavailable("No suitable market data")
            return SimpleNamespace(bars=list(bars))
        return ask
    return SimpleNamespace(daily_range=answer("daily", daily), minute_day=answer("minute", first_day)), asked


def test_any_symbol_with_daily_prices_has_figures(clock, order_cost):
    day = date(2026, 12, 14)
    router, asked = router_with(days(20))
    assert stock_figures(order_cost, router, clock, "ANY", day) == order_cost.stock(100, 1e8, 200)                                 # At the last close
    assert stock_figures(order_cost, router, clock, "ANY", day, 4.0) == order_cost.stock(4, 1e8, 200)
    assert asked[0] == ("daily", "ANY", clock.session_offset(day, -120), date(2026, 12, 13))                                       # Some stocks trade only on a few of them
    router, asked = router_with([*days(1, close=7, last=day), *days(5, volume=None)])    # Prices without volume, and one of the day itself
    assert stock_figures(order_cost, router, clock, "ANY", day) is None and len(asked) == 1


def test_a_symbol_on_its_first_day_has_figures_from_its_first_minutes(clock, order_cost):
    day = date(2026, 12, 14)
    first, asked = router_with(first_day=[*minutes("08:00", 30), *minutes("11:00", 39), *minutes("16:00", 30)])                  # Only the regular session counts
    found = stock_figures(order_cost, first, clock, "NEWCO", day)
    assert (found.price, found.days) == (100, 0) and found.dollar_volume == 3_900_000 and found.range_bps == pytest.approx(200)
    assert [x[0] for x in asked] == ["daily", "minute"]
    few, _ = router_with(first_day=minutes("11:00", 9))
    nothing, asked = router_with()
    assert stock_figures(order_cost, few, clock, "NEWCO", day) is None and stock_figures(order_cost, nothing, clock, "NEWCO", day) is None
    assert stock_figures(order_cost, nothing, clock, "NEWCO", date(2026, 12, 12)) is None and [x[0] for x in asked] == ["daily", "minute", "daily"]        # A Saturday


# ---- the files
def test_the_movement_around_the_order_has_its_own_weight(changed):
    """3 bps usually and 48 bps in this hour, with a weight of 0.75 for the hour: 3 x 16^0.75 = 24 bps in an average minute."""
    model = changed("day_pattern.json", "local_weight", value=0.75)
    apple = model.stock(*APPLE)
    assert model.usual_move(apple, 180, 48) == pytest.approx(24 * 0.8) and model.usual_move(apple, 0) == pytest.approx(3 * 4)


@pytest.mark.parametrize("damage,problem", [
    (lambda f: (f / "day_pattern.json").unlink(), "has no day_pattern.json"),
    (lambda f: (f / "model.json").write_text("{"), "model.json is not a JSON file"),
    (lambda f: (f / "model.json").write_bytes(b"\xff\xfe\x00"), "model.json is not a JSON file"),
    (change_json("model.json", lambda x: x.pop("spread")), "model.json: the entry 'spread' is missing"),
    (change_json("model.json", lambda x: x["cost"].pop("trees")), "model.json: the entry 'trees' is missing"),
    (change_json("model.json", set_in("cost", "trees", value=[])), "model.json: cost has no trees"),
    (change_json("model.json", set_in("cost", "trees", 0, "left", value=[0, -1, 3, -1, -1])), "model.json: cost: tree 1 has a node that leads nowhere or is reached twice"),
    (change_json("model.json", set_in("spread", "trees", 1, "value", value=[1.0])), "model.json: spread: tree 2 has lists of different lengths"),
    (change_json("model.json", lambda x: x["cost"].pop("unit")), "model.json: the entry 'unit' is missing"),
    (change_json("model.json", set_in("cost", "unit", value="bps")), "model.json: the unit of cost must be 'half spread', not 'bps'"),
    (change_json("model.json", set_in("cost", "base", value="much")), "model.json: cost: base must have numbers"),
    (change_json("model.json", set_in("cost", "features", value=["broker"])), "model.json: the features of cost must be some of broker, quote_bps, price"),
    (change_json("model.json", set_in("cost", "features", 0, value="symbol")), "model.json: the features of cost must be some of broker, quote_bps, price"),
    (change_json("model.json", set_in("spread", "features", 0, value="log_value")), "model.json: the features of spread must be some of price, log_dollar_volume, log_range_bps, days"),
    (change_json("model.json", set_in("sessions", value=30)), "model.json: it was trained with other properties of a stock than the app calculates (20 daily prices"),
    (change_json("model.json", set_in("lowest_range_bps", value=5)), "a range of at least 10 bps)"),
    (change_json("model.json", set_in("impact", "from_usd", value=1_000_000)), "model.json: impact: from_usd must be at least 1 USD and below full_from_usd"),
    (change_json("model.json", set_in("impact", "y", value=-1)), "model.json: impact: y must have numbers of at least 0"),
    (change_json("model.json", lambda x: x["error_90"].pop("average")), "model.json: the entry 'average' is missing"),
    (change_json("model.json", set_in("error_90", "new", value={"bps": 0.3, "share": 0.6})), "model.json: the entry 'of_spread' is missing"),
    (change_json("model.json", set_in("error_90", "known", "of_cost", value=-0.1)), "model.json: error_90: known: of_cost must have numbers of at least 0"),
    (change_json("model.json", set_in("brokers", value={})), "model.json: there are no brokers"),
    (change_json("model.json", set_in("brokers", "EX1", "number", value=0)), "model.json: two brokers have the same number"),
    (change_json("day_pattern.json", set_in("minutes", value=[0, 400])), "day_pattern.json: minutes must be whole numbers"),
    (change_json("day_pattern.json", set_in("move", 1, "factors", value=[1, 1])), "day_pattern.json: move has 2 factors for 6 steps of the day"),
    (change_json("day_pattern.json", set_in("spread", 1, "max_quote_bps", value=5)), "day_pattern.json: the last kind of stock in spread must have no limit"),
    (change_json("day_pattern.json", set_in("local_weight", value=1.5)), "day_pattern.json: local_weight must be at most 1"),
    (change_json("day_pattern.json", lambda x: x["estimate"]["move_bps"].pop("log_price")), "day_pattern.json: the entry 'log_price' is missing")])
def test_a_missing_or_faulty_file_switches_the_model_off_with_one_clear_line(tmp_path, caplog, damage, problem):
    folder = shutil.copytree(EXAMPLE, tmp_path / "model")
    assert load_order_cost_model(folder) is not None and not caplog.records
    damage(folder)
    with caplog.at_level(logging.WARNING):
        assert load_order_cost_model(folder) is None
    [record] = caplog.records
    assert problem in record.getMessage() and "\n" not in record.getMessage()


@pytest.mark.skipif(not all((TRAINED / name).is_file() for name in FILES), reason="the trained model is not in this copy of the project")
def test_the_trained_model_is_plausible():
    model = load_order_cost_model(TRAINED)
    assert model is not None
    large, small, thin = model.stocks([(270, 1.2e10, 150, 20), (25, 2e7, 350, 20), (8, 3e5, 500, 20)])
    assert 0 < large.quote_bps < 3 < small.quote_bps < thin.quote_bps and large.move_bps < small.move_bps
    opening, noon = (model.expected_cost(large, 25_000, 25_000 / large.price, position=p) for p in (0, 180))
    assert opening.lowest_bps <= opening.bps <= opening.highest_bps and opening.bps > noon.bps and noon.bps < 5 and noon.error_bps > 0
    costs = [model.expected_cost(x, 5_000, 5_000 / x.price).bps for x in (large, small, thin)]
    assert costs == sorted(costs) and model.expected_cost(large, 20_000_000, 74_000).bps > model.expected_cost(large, 50_000, 185).bps
    assert model.expected_cost(model.stock(25, 2e7, 350, 1), 5_000, 200).new_stock
