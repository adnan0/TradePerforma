"""The pattern of the trading day: the arithmetic of the scripts that learn it (small invented data, no internet), and the released file when it is there."""
import importlib.util
import json
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import numpy as np
import pandas as pd
import pytest
from helpers import FIXTURES, fill

from trade_performer.domain.enums import Direction, ExecutionType, TradeStatus
from trade_performer.domain.models import Bar, Fill, Trade
from trade_performer.domain.services.execution_quality import BarSeries, assess_trades
from trade_performer.domain.services.order_cost import OrderCostModel, daily_properties, first_day_properties
from trade_performer.domain.services.sessions import MINUTE, SessionClock, day_positions
from trade_performer.infrastructure.config.settings import ROOT

MODEL = ROOT / "data" / "models" / "order_cost"
COSTS = json.loads((FIXTURES / "order_cost" / "model.json").read_text(encoding="utf-8"))            # The invented costs of the app's own tests


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


collect, train = script("collect_prices"), script("train_day_pattern")


# ---- the released file. It is not in every copy of the project
@pytest.fixture(scope="module")
def pattern():
    path = MODEL / "day_pattern.json"
    if not path.is_file():
        pytest.skip("the trained model is not in this copy of the project")
    return json.loads(path.read_text(encoding="utf-8"))


def per_minute(pattern, one):
    return np.asarray(one["factors"])[np.searchsorted(pattern["minutes"], np.arange(390), side="right") - 1]


def test_the_file_holds_averages_and_no_table_by_symbol(pattern):
    assert set(pattern) == {"version", "created", "period", "period_start", "period_end", "source", "minutes", "move", "spread", "local_weight", "range_90", "bounce", "estimate", "tests"}
    assert (MODEL / "day_pattern.json").stat().st_size < 20_000 and not (MODEL / "moves.csv.gz").exists()
    assert set(pattern["estimate"]["move_bps"]) == {"intercept", "log_price", "log_dollar_volume", "log_range_bps"}
    assert OrderCostModel(COSTS, pattern).pattern_version == pattern["version"]                      # The app can read it


def test_prices_move_most_and_spreads_are_widest_just_after_the_open(pattern):
    for one in (*pattern["move"], *pattern["spread"]):
        day = per_minute(pattern, one)
        assert day[:5].mean() > day[5:30].mean() > day[120:300].mean()
    for one in pattern["move"]:
        day = per_minute(pattern, one)
        assert day.mean() == pytest.approx(1, abs=0.01) and day[385:].mean() > day[120:300].mean()
        assert pattern["tests"]["first_5_minutes_against_midday"]["movement"] == train.against_midday(day)


def test_a_stock_moves_more_with_a_wider_daily_range_and_less_with_more_trading(pattern):
    line = pattern["estimate"]["move_bps"]
    assert 0.7 < line["log_range_bps"] < 1.1 and -0.2 < line["log_dollar_volume"] < 0
    usual = train.usual_moves(pd.DataFrame({"price": [250, 20], "dollar_volume": [1e10, 5e6], "range_bps": [170, 400]}), np.array(list(line.values())))
    assert 2 < usual[0] < 6 < usual[1] < 40                                 # A very large company, and a small one


@pytest.mark.parametrize("stocks", ["", "_hidden_stocks"])
@pytest.mark.parametrize("cost", ["", "_with_cost_error"])                      # With the uncertainty of the expected cost: the range on the screen
def test_about_nine_of_ten_invented_orders_were_inside_the_range(pattern, stocks, cost):
    shares = pattern["tests"][f"inside_range_percent{stocks}{cost}"]
    assert abs(shares["all"] - 90) < 2.5 and all(85 <= share <= 95 for share in shares.values())


def test_the_range_on_the_screen_also_holds_for_new_listings(pattern):
    shares = pattern["tests"]["new_stocks"]["inside_range_percent_with_cost_error"]
    assert set(shares) == {"all", "first_day", "second_to_fifth_day"} and all(85 <= share <= 95 for share in shares.values())


# ---- training and app must calculate the same
LEARNED = train.Learned(train.by_minute(np.linspace(3, 0.6, len(train.MOVE_STEPS)).round(3), train.MOVE_STEPS),
                        train.by_minute(np.linspace([1.5, 4], [0.9, 0.7], len(train.SPREAD_STEPS), axis=1).round(3), train.SPREAD_STEPS), np.array([-1.2, 0.04, -0.11, 0.9]))
FIT = {"local_weight": 0.8, "range_90": 2.1, "bounce": 0.7}


@pytest.fixture(scope="module")
def model():
    """What the app makes of a pattern as the training writes it."""
    return OrderCostModel(COSTS, train.as_file(LEARNED, FIT, date(2026, 8, 3), date(2026, 12, 28), {}))


@pytest.mark.parametrize("day", [date(2026, 11, 17), date(2026, 11, 27)])       # The second day ends at 13:00
def test_the_same_order_has_the_same_range_in_the_training_and_in_the_app(clock, config, model, day):
    rng = np.random.default_rng(day.day)
    opened, closed = clock.hours(day)
    length = (closed - opened) // MINUTE
    stocks = train.with_costs(pd.DataFrame({"price": [240.0, 20, 50, 4, 0.6], "dollar_volume": [1e10, 6e8, 2e6, 3e5, 1e5], "range_bps": [150.0, 120, 400, 700, 900],
                                            "days": [20, 20, 20, 8, 2]}, index=["BUSY", "CENT", "QUIET", "RARE", "PENNY"]), model)
    assert set(train.class_of(train.SPREAD_CLASSES, stocks.quote_bps, stocks.price)) == {0, 1}
    figures = dict(zip(stocks.index, model.stocks(list(stocks[["price", "dollar_volume", "range_bps", "days"]].itertuples(index=False, name=None)))))
    traded = rng.random((5, length)) < np.array([1, 0.9, 0.35, 0.05, 0.6])[:, None]
    path = stocks.price.to_numpy()[:, None] * np.exp(np.cumsum(rng.normal(0, 1, (5, length)) * np.array([4, 5, 10, 25, 25])[:, None] * 1e-4, axis=1))
    bars = pd.DataFrame([(s, m, round(float(path[i, m]), 4)) for i, s in enumerate(stocks.index) for m in np.flatnonzero(traded[i])], columns=["symbol", "minute", "close"])

    def bar(minute, close):
        return Bar(opened + minute * MINUTE, *[D(str(close))] * 4, D(100))
    odd = [bar(m, close) for m, close in ((-2, 9999), (-1, 0.01), (length, 9999))]                     # Before the open and after the close, which must not count
    series = {s: BarSeries([*odd, *(bar(int(m), c) for m, c in zip(b.minute, b.close))]) for s, b in bars.groupby("symbol")}
    close = train.day_matrix(bars, stocks.index, length)

    compared, without_reference = [], 0
    for sent in (30, 60, 75, 474, length * 30 + 6, length * 60 - 1500, length * 60 - 70, *rng.integers(60, length * 60 - 960, 25).tolist()):
        for count in (1, 3):
            seconds = np.sort(sent + rng.integers(500, 60_000 if sent > length * 60 - 960 else 900_000, (5, count)) / 1000, axis=1)
            prices, shares, side = (path[:, [sent // 60]] * rng.uniform(0.99, 1.01, (5, count))).round(4), rng.integers(1, 500, (5, count)), rng.choice([-1.0, 1.0], 5)
            table = pd.DataFrame(train.measure_orders(close, stocks, LEARNED, sent / 60, seconds / 60, prices, shares / shares.sum(axis=1, keepdims=True), side)).set_index("symbol")
            width = pd.Series(train.half_width(FIT["range_90"], FIT["bounce"], train.usual_move(table.move_bps, table.local_bps, FIT["local_weight"]), table.variance, table.quote), table.index)
            trades = [Trade(s, Direction.LONG if side[i] > 0 else Direction.SHORT, tuple(Fill(e, e.quantity) for e in (
                fill(s, "BUY" if side[i] > 0 else "SELL", int(shares[i, k]), prices[i, k], opened + timedelta(seconds=float(seconds[i, k])), clock=clock,
                     order_time=opened + timedelta(seconds=sent), order_id="one", execution_type=ExecutionType.ALGO) for k in range(count))), (), TradeStatus.OPEN)
                for i, s in enumerate(stocks.index)]
            found = assess_trades(trades, series, clock, config, model, {t.trade_id: figures[t.symbol] for t in trades})
            for t in trades:
                q = found[t.trade_id]
                if t.symbol not in table.index:
                    assert q.slippage_bps.value is None
                    without_reference += 1
                    continue
                assert float(q.slippage_bps.value) == pytest.approx(table.slippage[t.symbol], abs=1e-6)
                assert q.normal.random == pytest.approx(width[t.symbol], rel=1e-9)
                compared.append(np.isnan(table.local_bps[t.symbol]))
    assert len(compared) > 200 and 20 < sum(compared) < len(compared) - 100 and without_reference > 20       # Orders with and without enough prices around them


def test_the_range_on_the_screen_also_has_the_uncertainty_of_the_cost(clock, config, model):
    """Orders as the training invents them: 10,000 USD at an unknown broker, in stocks of every kind, the last one new."""
    opened, rng = clock.hours(date(2026, 11, 17))[0], np.random.default_rng(3)
    stocks = train.with_costs(pd.DataFrame({"price": [250.0, 20, 50, 4, 0.5], "dollar_volume": [1e10, 6e8, 2e6, 3e5, 1e5], "range_bps": [150.0, 120, 400, 700, 900],
                                            "days": [20, 20, 20, 20, 2]}, index=["BUSY", "CENT", "QUIET", "SMALL", "NEW"]), model)
    figures = dict(zip(stocks.index, model.stocks(list(stocks[train.PROPERTIES].itertuples(index=False, name=None)))))
    price = stocks.price.to_numpy()
    close = (price[:, None] * np.exp(np.cumsum(rng.normal(0, 5e-4, (5, 390)), axis=1))).round(4)
    series = {s: BarSeries([Bar(opened + m * MINUTE, *[D(str(c))] * 4, D(100)) for m, c in enumerate(row)]) for s, row in zip(stocks.index, close.tolist())}
    for sent in (90, 12_000, 23_300):                                                                   # Just after the open, at midday, just before the close
        table = pd.DataFrame(train.measure_orders(close, stocks, LEARNED, sent / 60, np.full((5, 1), (sent + 20) / 60), price[:, None], np.ones((5, 1)), np.ones(5)))
        error = train.cost_errors(table, model)
        width = train.half_width(FIT["range_90"], FIT["bounce"], train.usual_move(table.move_bps, table.local_bps, FIT["local_weight"]), table.variance, table.quote, error)
        trades = [Trade(s, Direction.LONG, (Fill(e, e.quantity),), (), TradeStatus.OPEN) for s, e in (
            (s, fill(s, "BUY", train.ORDER_USD / p, p, opened + timedelta(seconds=sent + 20), clock=clock, order_time=opened + timedelta(seconds=sent))) for s, p in stocks.price.items())]
        found = [assess_trades(trades, series, clock, config, model, {t.trade_id: figures[t.symbol] for t in trades})[t.trade_id] for t in trades]
        assert [float(q.expected_cost_bps.value) for q in found] == pytest.approx((table.slippage - table.excess).tolist(), abs=1e-6)
        assert [float(q.normal.half_width) for q in found] == pytest.approx(width.tolist(), abs=2e-6) and (error > 0).all()


def test_the_properties_of_a_stock_are_those_of_the_app(clock):
    rng = np.random.default_rng(4)
    sessions = clock.sessions_between(date(2026, 8, 3), date(2026, 9, 30))
    rows = [(s, pd.Timestamp(d), c, c * (1 + r), c * (1 - r), int(v)) for s, n in (("OLD", 40), ("NEW", 3), ("ONE", 1)) for d, c, r, v in zip(
        sessions[-n:], rng.uniform(5, 50, n).round(2), rng.choice([0, 0.001, 0.02, 0.05], n), rng.integers(1, 1e6, n))]
    daily = pd.DataFrame(rows, columns=["symbol", "day", "close", "high", "low", "volume"])
    found = train.properties(daily.sample(frac=1, random_state=1))
    assert found.groupby("symbol").size().to_dict() == {"OLD": 39, "NEW": 2}                         # Nothing is known before the first day
    for (day, symbol), x in found.iterrows():
        bars = [Bar(d.to_pydatetime().replace(tzinfo=UTC), D(1), *(D(repr(float(v))) for v in (h, low, c)), D(v)) for s, d, c, h, low, v in rows if s == symbol]
        bars.append(Bar(datetime(2026, 8, 1, tzinfo=UTC), D(1), D(9), D(1), D(1), D(0)))             # A day without a trade
        assert (x.dollar_volume, x.range_bps, x.days) == pytest.approx(daily_properties(bars, day.date()))


def test_the_properties_on_the_first_day_are_those_of_the_app(clock):
    rng, opened = np.random.default_rng(5), clock.hours(date(2026, 11, 17))[0]
    minute = np.sort(rng.choice(np.arange(95, 390), 40, replace=False))                              # The first trade comes one and a half hours after the open
    close = rng.uniform(19, 21, 40).round(2)
    high, low, volume = close + 0.05, close - 0.04, rng.integers(1, 5000, 40)
    bars = [Bar(opened + int(m) * MINUTE, D(1), *(D(repr(float(v))) for v in x), D(int(v))) for m, *x, v in zip(minute, high, low, close, volume)]
    for at in (minute[0] + 0.5, minute[9] + 0.99, minute[9] + 1.0, 250.25, 389.9):
        ours, theirs = train.first_day_properties(minute, high, low, close, volume, at), first_day_properties(bars, opened, opened + timedelta(minutes=float(at)))
        assert (ours is None) == (theirs is None) == (at < minute[9] + 1)
        assert ours is None or (*ours, 0) == pytest.approx(theirs)


# ---- the time of day
def test_place_in_the_day_also_on_short_days():
    assert train.position([0, 5.9, 329, 330, 389]).tolist() == [0, 5, 329, 330, 389]
    assert train.position([0, 149, 150, 209], 210).tolist() == [0, 149, 330, 389]              # Closes at 13:00: the last hour is counted from the close
    assert all(tuple(train.position(np.arange(n), n)) == day_positions(n) for n in (390, 210))      # The same as in the app
    assert train.step_of(np.array([0, 4, 5, 6, 389]), (0, 5, 10, 389)).tolist() == [0, 0, 1, 1, 3] and train.lengths((0, 5, 10, 389)).tolist() == [5, 5, 379, 1]
    day = train.by_minute([[4, 2, 1], [1, 1, 1]], (0, 5, 10))
    assert day.shape == (2, 390) and day[0, [0, 4, 5, 9, 10, 389]].tolist() == [4, 4, 2, 2, 1, 1]


def test_the_factors_find_a_known_pattern():
    steps = train.lengths(train.MOVE_STEPS)
    true = np.linspace(3, 0.5, len(steps))
    true /= (true * steps).sum() / 390
    stocks = pd.DataFrame(np.outer([1.0, 7.0, 40.0], true))
    assert train.day_factors(stocks, steps) == pytest.approx(true)
    trades = np.random.default_rng(0).dirichlet(np.ones(len(true)), 3)
    factors = train.day_factors(stocks, trades)
    assert (factors * trades.mean(axis=0)).sum() == pytest.approx(1) and factors / factors[0] == pytest.approx(true / true[0])


def test_the_first_minutes_against_midday():
    factors = np.r_[np.full(5, 3.0), np.full(115, 9.0), np.full(180, 0.75), np.full(90, 9.0)]
    assert train.against_midday(factors) == 4


def test_every_part_of_the_day_has_its_own_share():
    places = np.array([0, 4, 5, 29, 30, 119, 120, 299, 300, 359, 360, 389])
    orders = pd.DataFrame({"place": places, "trades": 30_000, "kind": "seconds", "local_bps": 1.0, "inside": np.isin(places, [0, 5, 29, 120, 299, 300])})
    shares = train.shares_inside(orders)
    assert {k: shares[k] for k in ("all", "first_5_minutes", "first_30_minutes", "morning", "midday", "afternoon", "last_30_minutes")} == {
        "all": 50, "first_5_minutes": 50, "first_30_minutes": 75, "morning": 0, "midday": 100, "afternoon": 50, "last_30_minutes": 0}
    assert shares["busy_stocks"] == 50 and not {"quiet_stocks", "few_prices_around", "several_fills"} & set(shares)      # No orders, no share


# ---- learning
def invented_averages(rng):
    """12 stocks, one of them with a day that is upside down. Six have a spread of one cent, which does not change during the day."""
    names = [f"S{i}" for i in range(12)]
    steps, spreads = len(train.MOVE_STEPS), len(train.SPREAD_STEPS)
    move, spread = np.outer(rng.uniform(2, 9, 12), np.linspace(3, 0.5, steps)), np.outer(rng.uniform(1, 20, 12), np.linspace(4, 0.7, spreads))
    move[0], spread[0], spread[6:] = move[0][::-1], spread[0][::-1], 2.0
    market = pd.DataFrame({"symbol": names, "price": 20.0, "dollar_volume": 10 ** rng.uniform(5, 9, 12), "range_bps": rng.uniform(50, 900, 12), "values": 390})
    counts = pd.DataFrame(np.tile(train.lengths(train.MOVE_STEPS), (12, 1)))
    market = pd.concat([market.assign(total=390 * 0.02 * market.range_bps), counts], axis=1)
    frames = (pd.DataFrame(move, names), pd.DataFrame(spread, names), pd.DataFrame(np.full((12, spreads), 1 / spreads), names))
    return train.Averages(*frames, pd.Series([1] * 6 + [0] * 6, index=names), market)


def test_a_hidden_stock_changes_nothing():
    a = invented_averages(np.random.default_rng(6))
    hidden, seen = a.learn({"S0"}), a.learn()
    without = train.Averages(*(t.drop("S0") for t in (a.move, a.spread, a.trades, a.kind)), a.market[a.market.symbol != "S0"]).learn()
    assert all(np.array_equal(getattr(hidden, k), getattr(without, k)) for k in ("move", "spread", "line")) and not np.allclose(hidden.move, seen.move)
    assert hidden.spread[0] == pytest.approx(1) and hidden.spread[1][0] > 3 * hidden.spread[1][-1]
    line = np.exp(hidden.line @ [1, np.log(20), np.log(1e7), np.log(300)])                          # The movement of these stocks is a 50th of their daily range
    assert line == pytest.approx(6, rel=0.02)


def test_quiet_stocks_count_as_much_as_busy_ones():
    rng, n = np.random.default_rng(7), 3000
    stocks = pd.DataFrame({"price": np.exp(rng.normal(3, 1, n)), "dollar_volume": np.exp(rng.normal(16, 2, n)), "range_bps": np.exp(rng.normal(5.5, 0.5, n)), "values": 390})
    stocks.loc[:299, "values"] = 30
    stocks["move_bps"] = 0.02 * stocks.range_bps * np.where(stocks["values"] == 30, 2, 1)              # One stock in ten is quiet and moves twice as much
    line = train.learn_line(stocks)
    assert np.median(stocks.move_bps / train.usual_moves(stocks, line)) == pytest.approx(1 / np.sqrt(2), rel=0.1)       # In the middle of both, not near the many busy ones
    assert np.exp(train.learn_line(stocks[300:]) @ [1, 3, 16, 5.5]) == pytest.approx(0.02 * np.exp(5.5))


def test_the_linear_model_is_not_bent_by_odd_stocks():
    rng = np.random.default_rng(2)
    x = rng.normal(0, 1, (500, 3))
    y = 1 + x @ [0.5, -0.2, 0.9] + rng.normal(0, 0.05, 500)
    y[:20] += 8
    assert train.fit_logs(x, y) == pytest.approx([1, 0.5, -0.2, 0.9], abs=0.02)


# ---- movement and quotes
def test_movement_counts_from_the_close_before_and_allows_for_gaps():
    symbol, minute = np.array([0, 0, 0, 0, 1, 1]), np.array([0, 1, 5, 20, 3, 4])
    opened, close = np.full(6, 100.0), np.array([101.0, 102.0, 104.0, 100.0, 50.0, 51.0])
    move, usable = train.minute_moves(symbol, minute, opened, close)
    assert usable.tolist() == [True, True, True, False, False, True]              # A gap of 15 minutes and the first trade of the day at minute 3 say nothing
    assert move[[0, 1, 2, 5]] == pytest.approx([1e4 * np.log(1.01), 1e4 * np.log(102 / 101), 1e4 * np.log(104 / 102) / 2, 1e4 * np.log(51 / 50)])


def test_the_movement_of_a_whole_market_is_corrected_for_the_time_of_day(clock, tmp_path, monkeypatch):
    names = [f"S{i:04d}" for i in range(1500)]                                    # So many that small whole numbers would overflow
    early = pd.DataFrame({"symbol": np.repeat(names, 3), "minute": np.tile([0, 1, 2], 1500), "open": 10.0, "trades": 5})
    early["close"] = np.tile(10 * np.exp(np.cumsum([6e-4, -4e-4, 2e-4])), 1500)
    late = pd.DataFrame({"symbol": names[7], "minute": [200, 201, 202], "open": 10.0, "trades": 5, "close": 10 * np.exp(np.cumsum([0, 1e-4, 1e-4]))})
    (tmp_path / "market_minutes").mkdir()
    table = pd.concat([early, late]).sort_values(["symbol", "minute"]).astype({"symbol": "category", "minute": "int16"})
    table.to_parquet(tmp_path / "market_minutes" / "2026-11-17.parquet")
    monkeypatch.setattr(train, "PRICES", tmp_path)
    factors = np.r_[6.0, 4, 2, np.ones(387)]
    market = train.read_market(clock).set_index("symbol")
    assert len(market) == 1500 and train.measured(market, factors) == pytest.approx(1) and market["values"].max() == 5 and market.price["S0000"] == pytest.approx(10, rel=1e-3)


def test_quotes_that_cannot_be_right_are_left_out():
    good = [("X", 100.00, 100.02)] * 9
    bad = [("X", 0.0, 100.02), ("X", 100.05, 100.02), ("X", 100.02, 100.02), ("X", 90.0, 110.0)]
    quotes = pd.DataFrame(good + bad, columns=["symbol", "bid", "ask"]).assign(place=200)
    clean, counts = train.clean_quotes(quotes)
    assert counts == {"all": 13, "one_sided": 1, "crossed": 1, "locked": 1, "absurdly_wide": 1}
    assert len(clean) == 9 and clean.half_bps.iloc[0] == pytest.approx(0.01 / 100.01 * 1e4)


def test_a_stock_belongs_to_the_first_class_it_fits():
    classes = [{"max_spread_cents": 1.2, "max_quote_bps": None}, {"max_spread_cents": None, "max_quote_bps": 5}, {"max_spread_cents": None, "max_quote_bps": None}]
    # $300 with 0.3 bps is 1.8 cents wide; $2 with 25 bps is one cent wide; $50 with 40 bps is 40 cents wide
    assert train.spread_cents([0.3, 25, 40], [300, 2, 50]) == pytest.approx([1.8, 1.0, 40])
    assert train.class_of(classes, [0.3, 25, 40], [300, 2, 50]).tolist() == [1, 0, 2]


# ---- the normal range
def test_the_variance_of_several_fills_is_the_double_sum():
    factors = np.linspace(2, 0.5, 390)
    clock = train.variance_clock(factors)
    start, times, weights = np.array([10.25]), np.array([[11.0, 14.5, 30.0]]), np.array([[0.5, 0.3, 0.2]])
    fine = np.arange(10.25, 30.0, 0.001) + 0.0005
    v = [(factors[fine[fine < t].astype(int)] ** 2).sum() * 0.001 for t in times[0]]
    expected = sum(weights[0, i] * weights[0, j] * min(v[i], v[j]) for i in range(3) for j in range(3))
    assert train.order_variance(clock, start, times, weights)[0] == pytest.approx(expected, rel=1e-3)
    assert train.order_variance(clock, start, times[:, :1], np.ones((1, 1)))[0] == pytest.approx(v[0], rel=1e-3)
    assert train.variance_clock(factors, 210)[-1] - train.variance_clock(factors, 210)[150] == pytest.approx((factors[330:] ** 2).sum())


def test_usual_move_mixes_the_stock_and_the_hour():
    assert train.usual_move([4, 4], [16, np.nan], 0.5) == pytest.approx([8, 4])


def test_the_reference_is_the_last_completed_minute():
    close = np.array([[10.0, 11.0, np.nan, np.nan, 12.0, np.nan, np.nan, np.nan, np.nan, np.nan, np.nan]])
    found = {minute: tuple(float(x[0]) for x in train.reference_prices(close, minute)) for minute in (1.0, 2.5, 4.9, 5.0, 10.0)}
    assert found == {1.0: (10, 1), 2.5: (11, 2), 4.9: (11, 2), 5.0: (12, 5), 10.0: (12, 5)}
    assert all(np.isnan(train.reference_prices(close, minute)[0][0]) for minute in (0.5, 10.1))        # Before the first full minute; older than five minutes


def test_local_movement_needs_ten_values_and_ignores_the_time_of_day():
    factors = np.linspace(3, 1, 120)
    signs = np.where(np.arange(120) % 2, 1, -1)
    close = np.exp(np.cumsum(6e-4 * factors * signs))[None]
    assert train.local_moves(close, factors, 60.0)[0] == pytest.approx(6)
    few = np.where(np.arange(120) % 6 == 0, close, np.nan)                          # One trade every six minutes: every gap is too long
    assert np.isnan(train.local_moves(few, factors, 60.0)[0])


def invented_quotes(symbols, orders=14):
    """A quiet day: the bid is 99.90 and the ask 100.10, so half of the spread is 10 bps."""
    rows = [(s, k, i, 600 * (k + 1), 600 * (k + 1) + 5 + 60 * i) for s in symbols for k in range(orders) for i in range(3)]
    quotes = pd.DataFrame(rows, columns=["symbol", "order", "fill", "order_second", "second"])
    return quotes.assign(day=pd.Timestamp("2026-11-17"), length=390, place=quotes.second // 60, middle=100.0, half_bps=10.0)


def test_invented_fills_pay_the_usual_cost_on_average(tmp_path, monkeypatch):
    symbols = [f"S{i:03d}" for i in range(300)]
    (tmp_path / "minutes").mkdir()
    pd.DataFrame({"symbol": np.repeat(symbols, 390), "minute": np.tile(np.arange(390), 300), "close": 100.0}).to_parquet(tmp_path / "minutes" / "2026-11-17.parquet")
    monkeypatch.setattr(train, "PRICES", tmp_path)
    stocks = pd.DataFrame({"price": 100.0, "dollar_volume": 1e7, "range_bps": 200.0, "days": 20, "quote_bps": 10.0, "cost_share": np.tile([0.1, 0.5, 0.8], 100)}, index=symbols)
    flat = train.Learned(np.ones(390), np.ones((2, 390)), np.zeros(4))
    orders = train.replay(invented_quotes(symbols), lambda day, minute: stocks, flat)
    assert len(orders) == 300 * 14 * len(train.FILL_KINDS) and orders.slippage.between(-1e-9, 10 + 1e-9).all()           # Never worse than the quoted price
    assert orders.groupby(orders.symbol.map(stocks.cost_share)).excess.mean().tolist() == pytest.approx([0, 0, 0], abs=0.15)
    assert orders.groupby(orders.symbol.map(stocks.cost_share)).slippage.mean().tolist() == pytest.approx([1, 5, 8], abs=0.15)


def test_the_calculated_spread_is_compared_with_the_real_one():
    stocks = pd.DataFrame({"price": 100.0, "days": [20, 0, 3], "quote_bps": [10.0, 20.0, 2.5]}, index=["A", "B", "C"])
    pattern = train.Learned(np.ones(390), np.ones((2, 390)), np.zeros(4))
    found = train.compare_spreads(invented_quotes(["A", "B", "C", "UNKNOWN"], 2), lambda day, minute: stocks, pattern)
    assert len(found) == 6 and found.groupby("symbol").calculated.first().to_dict() == {"A": 10, "B": 20, "C": 2.5} and (found.real == 10).all()
    assert train.spread_accuracy(found) == {"calculated_to_real": 1.0, "typical_factor": 2.0, "orders": 6, "symbols": 3}
    pattern.spread[:, 600 // 60] = 3                                                                 # The time of the day counts: the first order is at 9:40
    assert train.compare_spreads(invented_quotes(["A"], 2), lambda day, minute: stocks, pattern).calculated.tolist() == [30, 10]


def test_the_range_is_found_again_in_simulated_orders(monkeypatch):
    pytest.importorskip("scipy")
    rng, n = np.random.default_rng(1), 20_000
    move, quote, variance = np.exp(rng.normal(1.5, 0.6, n)), np.exp(rng.normal(1, 1, n)), rng.uniform(0.1, 9, n)
    noise = rng.normal(0, 1, n) * np.sqrt(move ** 2 * variance + (0.5 * quote) ** 2)
    orders = pd.DataFrame({"excess": noise, "move_bps": np.exp(rng.normal(1.5, 0.6, n)), "local_bps": move, "variance": variance, "quote": quote})
    p = train.fit_range(orders)
    assert p["local_weight"] > 0.95 and p["range_90"] == pytest.approx(1.645, rel=0.05) and p["bounce"] == pytest.approx(0.82, rel=0.12)
    monkeypatch.setattr(train, "cost_errors", lambda orders, model: np.full(len(orders), 3.0))
    found = train.with_inside(orders, p, None)
    assert found.inside.mean() == pytest.approx(0.9, abs=0.01)
    assert found.inside_shown[found.inside].all() and found.inside_shown.sum() > found.inside.sum()       # With the uncertainty of the cost, a range is never narrower


# ---- the collection
@pytest.mark.parametrize("theirs,ours", [("ABRpD", "ABR.PRD"), ("PHXEp", "PHXE.PR"), ("AIIAr", "AIIA.RT"), ("AAC.WS", "AAC.WS"), ("BRK.B", "BRK.B"), ("XYZw", "XYZ.WI"), ("AAPL", "AAPL")])
def test_notation_of_the_directory(theirs, ours):
    assert collect.directory_symbol(theirs) == ours


def test_notation_of_the_price_service():
    assert collect.alpaca_symbol("NE.WS.A") == "NE.WSA" and collect.app_symbol("NE.WSA") == "NE.WS.A"
    assert all(collect.app_symbol(collect.alpaca_symbol(s)) == s for s in ("AAPL", "BRK.B", "AAC.WS", "ABR.PRD", "NE.WS.A"))


@pytest.mark.parametrize("symbol,name,etf,kind", [
    ("AAPL", "Apple Inc. - Common Stock", False, "stock"), ("SPY", "State Street SPDR S&P 500 ETF Trust", True, "ETF"),
    ("ET", "Energy Transfer LP Common Units", False, "stock"), ("AACIU", "Armada Acquisition Corp. III - Units", False, "unit"),
    ("AIIOW", "Robo.ai Inc. - Warrant", False, "warrant"), ("SCATR", "Southern Cross Acquisition II Corp. - Rights", False, "right"),
    ("ABR.PRD", "Arbor Realty Trust 6.375% Series D Cumulative Redeemable Preferred Stock", False, "preferred"),
    ("NMFCZ", "New Mountain Finance Corporation - 8.250% Notes due 2028", False, "note"),
    ("RLX", "RLX Technology Inc. American Depositary Shares, each representing the right to receive one (1) Class A ordinary share", False, "stock"),
    ("AAC.WS", "Ares Acquisition Corporation III Redeemable warrants, each whole warrant exercisable for one Class A ordinary share", False, "warrant")])
def test_kind_of_instrument(symbol, name, etf, kind):
    assert collect.kind_of(symbol, name, etf) == kind


def test_the_list_has_every_exchange_and_no_test_issues():
    nasdaq = ("Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares\nAAPL|Apple Inc. - Common Stock|Q|N|N|100|N|N\n"
              "ZXYZ.A|Nasdaq Symbology Test Common Stock|Q|Y|N|100|N|N\nFile Creation Time: 1229202603:01|||||||\n")
    other = ("ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol\nBRK.B|Berkshire Hathaway Inc. New Common Stock|N|BRK.B|N|100|N|BRK.B\n"
             "ABR$D|Arbor Realty Trust Series D Preferred Stock|N|ABRpD|N|100|N|ABR-D\nFile Creation Time: 1229202603:01||||||\n")
    alpaca = [{"symbol": s, "exchange": e, "name": n, "status": a, "tradable": t} for s, e, n, a, t in (
        ("AAPL", "NASDAQ", "Apple Inc.", "active", True), ("GLDW", "BATS", "Roundhill Gold WeeklyPay ETF", "active", True), ("ABCD", "OTC", "Over the counter", "active", True),
        ("GONE", "NYSE", "Gone Inc.", "inactive", True), ("HALT", "NASDAQ", "Halted Inc.", "active", False))]
    found = collect.listed_instruments(nasdaq, other, alpaca)
    assert found[["symbol", "exchange", "kind"]].values.tolist() == [["AAPL", "NASDAQ", "stock"], ["ABR.PRD", "NYSE", "preferred"], ["BRK.B", "NYSE", "stock"], ["GLDW", "Cboe BZX", "ETF"]]


def test_the_chosen_stocks_come_from_every_group():
    days = pd.date_range("2026-08-03", periods=4)
    rows = [(f"S{size}{level}{n}", d, price, dollars / price, 5000) for size, dollars in enumerate((5e5, 5e6, 5e7)) for level, price in enumerate((3, 50)) for n in range(9) for d in days]
    daily = pd.DataFrame(rows, columns=["symbol", "day", "close", "volume", "trades"])
    kinds = {s: "ETF" if s.endswith(("7", "8")) else "stock" for s in daily.symbol.unique()}
    found = collect.choose_stocks(daily, kinds, 4)
    assert found.groupby(["turnover", "level", "kind"]).size().unstack().values.tolist() == [[2, 5]] * 6
    assert found.equals(collect.choose_stocks(daily, kinds, 4)) and found.quotes.sum() == 6 * 6


def test_invented_orders_lie_in_the_day_and_their_fills_after_them():
    for seconds in (390 * 60, 210 * 60):
        moments = collect.order_moments(seconds, np.random.default_rng(1))
        assert {k for _, k, _, _ in moments} == {0, 1, 2} and len({n for n, *_ in moments}) == 14
        assert all(0 <= order < fill < seconds for _, _, order, fill in moments)
        assert sum(order < 300 for _, k, order, _ in moments if k == 0) == 4


def test_days_are_spread_over_the_whole_period():
    sessions = SessionClock().sessions_between(*collect.PERIOD)
    chosen = collect.spread_out(sessions, collect.QUOTE_DAYS, np.random.default_rng(11))
    assert len(set(chosen)) == collect.QUOTE_DAYS and chosen == sorted(chosen) and {d.month for d in chosen} == {8, 9, 10, 11, 12}


def test_a_stock_counts_as_new_for_five_trading_days(clock):
    sessions = clock.sessions_between(date(2026, 8, 3), date(2026, 8, 31))
    rows = [(s, pd.Timestamp(d)) for s, first in (("OLD", 0), ("NEW", 3), ("FUND", 17), ("NOTE", 5)) for d in sessions[first:]]
    kinds = {"OLD": "stock", "NEW": "stock", "FUND": "ETF", "NOTE": "note"}
    found = dict(collect.new_listings(pd.DataFrame(rows, columns=["symbol", "day"]), kinds, sessions))
    assert found == {**dict.fromkeys(sessions[3:8], ["NEW"]), **dict.fromkeys(sessions[17:], ["FUND"])}


def test_orders_in_new_stocks_are_spread_over_the_whole_day():
    moments = collect.new_moments(390 * 60, np.random.default_rng(1))
    orders = sorted({order for _, _, order, _ in moments})
    assert len(orders) == 6 and orders[0] < 90 * 60 and orders[-1] > 320 * 60 and all(order < fill < 390 * 60 for _, _, order, fill in moments)
