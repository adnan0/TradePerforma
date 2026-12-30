"""The order cost model: the script that trains it, tried with a small made-up market, and the finished file when this computer has it."""
import importlib.util
import json
import sys
import zipfile
from datetime import UTC, datetime, time

import numpy as np
import pandas as pd
import pytest

from trade_performer.domain.models import Bar
from trade_performer.domain.services.order_cost import OrderCostModel, OrderToPrice, SpreadModel, daily_properties
from trade_performer.infrastructure import tracking
from trade_performer.infrastructure.config.settings import ROOT

spec = importlib.util.spec_from_file_location("train_cost_model", ROOT / "scripts" / "train_cost_model.py")
script = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = script                 # The dataclasses of the script look their module up
spec.loader.exec_module(script)

REAL = ROOT / "data" / "models" / "order_cost" / "model.json"
PATTERN = json.loads((ROOT / "tests" / "fixtures" / "order_cost" / "day_pattern.json").read_text(encoding="utf-8"))
SHARE = {"FIBS": 0.1, "HOOD": 0.4, "WBUS": 0.6}         # Made up: the share of the half spread that an order pays
NEW = {"NEWA": "2026-09-08", "NEWB": "2026-10-07", "NEWC": "2026-11-05", "NEWD": "2026-11-09"}


# ---- a made-up market
def true_half_spread(price, dollar_volume, range_bps):
    return np.maximum(4 * (dollar_volume / 1e7) ** -0.4 * (range_bps / 200) ** 0.5, 5_000 * np.where(price >= 1, 0.01, 0.0001) / price)


def market() -> pd.DataFrame:
    """200 old stocks and four new ones: price, dollars traded a day, and daily range."""
    rng, n = np.random.default_rng(7), 204
    names = [f"{chr(65 + i // 26)}{chr(65 + i % 26)}X" for i in range(200)] + list(NEW)
    x = pd.DataFrame({"price": np.exp(rng.uniform(0.5, 5.5, n)), "volume": np.exp(rng.uniform(14, 21, n)), "range": np.exp(rng.uniform(4, 6.5, n))}, index=names)
    return x.assign(quote=true_half_spread(x.price, x.volume, x.range))


def write_market(folder):
    m, rng, days = market(), np.random.default_rng(8), pd.bdate_range("2026-06-15", "2026-11-30")
    bars = pd.DataFrame([{"symbol": s, "day": d, "open": r.price, "high": r.price * (1 + r.range / 20_000), "low": r.price * (1 - r.range / 20_000), "close": r.price,
                          "volume": r.volume / r.price, "trades": 100, "vwap": r.price}
                         for s, r in m.iterrows() for d in days if d >= pd.Timestamp(NEW.get(s, "2026-06-15"))])
    for part in ("prices", "execution_reports"):
        (folder / part).mkdir(parents=True)
    bars.to_parquet(folder / "prices" / "daily_bars.parquet")
    pd.DataFrame({"symbol": m.index, "exchange": "NYSE", "name": m.index, "kind": ["stock", "ETF"] * (len(m) // 2)}).to_csv(folder / "prices" / "listed.csv", index=False)
    for month in (*script.MONTHS, script.NOVEMBER):
        known = [s for s in m.index if NEW.get(s, "2026-06-15")[:7].replace("-", "") <= month]
        for firm, share in SHARE.items():
            lines = []
            for s in known:
                r = m.loc[s]
                for value, size in ((500, 250), (4_000, 1_000), (30_000, 20_000), (600_000, 200_000)):
                    extra = 0.5 * r.range / 1.665 * (value / r.volume) ** 0.5 if value > 500_000 else 0
                    cost = (share * r.quote + extra) * rng.normal(1, 0.03)
                    lines.append(report_line(RprtEntityCd=firm, RptDate=month, Symbol=s, OrderSize=size, CvrdOrderCnt=50, CvrdOrderSize=50 * value,
                                             CvrdOrderQty=50 * value / r.price, ExctdOrderMidPtAvg=r.price, ExctdOrderAvgQuotSprd=2 * r.quote * r.price / 10_000,
                                             AvgEffctvSprdPct=2 * cost / 10_000))
            write_report(folder / "execution_reports" / f"{firm}{month}.zip", lines)


def report_line(**values) -> str:
    base = {"RprtEntityCd": "HOOD", "RptDate": "202609", "Symbol": "ABC", "LotSizeFlag": "ODD", "OrderSize": 1000, "OrderType": "MXXNN",
            "CvrdOrderCnt": 4, "CvrdOrderSize": 8000, "CvrdOrderQty": 80, "CvrdOrderExctdQty": 0, "CvrdOrderExctdAwayQty": 80,
            "ExctdOrderMidPtAvg": 100, "ExctdOrderAvgQuotSprd": 0.10, "AvgEffctvSprdPct": 0.0004}
    return "|".join(str(v) for v in (base | values).values())


def write_report(path, lines) -> None:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{path.stem}.txt", "\n".join(["|".join(script.COLUMNS), *lines]))


@pytest.fixture(scope="module")
def made_up(tmp_path_factory):
    """The script with the folders of the made-up market, small trees, and a finished training."""
    pytest.importorskip("sklearn")
    folder = tmp_path_factory.mktemp("market")
    write_market(folder)
    with pytest.MonkeyPatch.context() as patch:
        for name, value in {"REPORTS": folder / "execution_reports", "TABLE": folder / "order_costs", "PRICES": folder / "prices", "OUT": folder / "model.json",
                            "BASKET": 10, "COST_SETTINGS": {**script.COST_SETTINGS, "max_iter": 60, "min_samples_leaf": 10},
                            "SPREAD_SETTINGS": {**script.SPREAD_SETTINGS, "max_iter": 80, "min_samples_leaf": 5}}.items():
            patch.setattr(script, name, value)
        assert script.main([]) == 0
        yield folder / "model.json"


def test_the_training_works_for_stocks_that_it_has_never_seen(made_up):
    file = script.read_file(made_up)
    tests = file["tests"]["august to october"]
    for name in ("broker known", "broker not known"):
        result = tests[name]["all"]
        assert result["error"] < 0.5 * result["flat_number"] and 0.85 < result["covered"] <= 1, name
    assert tests["broker known"]["all"]["expected_average"] == pytest.approx(tests["broker known"]["all"]["real_average"], rel=0.1)
    assert tests["calculated spread"]["half_within_factor"] < 1.3 and 0.85 < tests["50 stocks together"]["covered"] <= 1
    assert tests["paid share of the half spread"]["Fidelity"] < tests["paid share of the half spread"]["Webull"]
    assert file["impact"]["y"] == pytest.approx(0.5, abs=0.02) and file["error_90"]["average"]["of_spread"] < file["error_90"]["known"]["of_spread"] + 0.05
    new = tests["first listed"]                                             # NEWA is a stock, NEWB a fund. The model saw neither of them in the test
    assert new["stocks, 1 day of prices"]["orders"] == new["funds, 5 days of prices"]["orders"] == 600
    assert new["stocks, 1 day of prices"]["error"] < new["stocks, 1 day of prices"]["flat_number"]


def test_the_app_reads_the_file_and_gets_the_same_costs(made_up):
    file = script.read_file(made_up)
    app, m = OrderCostModel(file, PATTERN), market().iloc[::20]
    x = pd.DataFrame([{"symbol": s, "firm": firm, "price": r.price, "dollar_volume": r.volume, "range_bps": r.range, "days": 20, "value": value,
                       "shares": value / r.price, "market": 1, "month": "202611", "lot": "ODD", "size": 1000, "orders": 1, "quote_bps": 1.0, "cost_bps": 1.0}
                      for s, r in m.iterrows() for firm in SHARE for value in (40, 9_000, 25_000, 400_000)])
    x = script.examples(x.drop(columns=["dollar_volume", "range_bps", "days"]), x.groupby("symbol")[["dollar_volume", "range_bps", "days"]].first())
    model = script.from_file(file)
    costs, names = model.costs(x), {firm: script.BROKERS[firm][0] for firm in SHARE}
    own = costs[np.arange(len(x)), x.firm.map(model.brokers)]
    for broker, expected in ((names.get, own), (lambda firm: None, np.median(costs, axis=1))):
        orders = [OrderToPrice(app.stock(r.price, r.dollar_volume, r.range_bps), r.value, r.shares, True, broker(r.firm)) for r in x.itertuples()]
        assert [c.bps for c in app.expected_costs(orders)] == pytest.approx(expected, abs=1e-6)


def test_the_final_test_is_kept_and_a_changed_file_is_refused(made_up, capsys):
    """201 stocks: NEWA is an old one in November, NEWB has fewer than 20 days of prices when the month begins."""
    assert script.main(["--final-test"]) == 0
    file = script.read_file(made_up)
    november = file["tests"]["november"]
    result = november["broker known"]["all"]
    assert result["stocks"] == 201 and result["error"] < 0.5 * result["flat_number"] and list(november["factor of the size"]["500,000 to inf USD"])[0] == "202611"
    assert {"funds, 1 day of prices", "stocks, 5 days of prices"} <= set(november["first listed"])
    assert script.main([]) == 0 and script.read_file(made_up) == file                           # The same training gives the same file
    script.write_file({**file, "impact": {**file["impact"], "y": 0.9}}, made_up)
    capsys.readouterr()
    assert script.main(["--final-test"]) == 1 and "changed after the training" in capsys.readouterr().out
    script.write_file(file, made_up)


def test_a_run_is_recorded_in_mlflow(made_up, monkeypatch, tmp_path):
    pytest.importorskip("mlflow")
    real = tracking.open_tracking
    monkeypatch.setattr(tracking, "open_tracking", lambda name: real(name, tmp_path))           # Never the records of the user
    assert script.main(["--track", "made up"]) == 0
    import mlflow
    run = mlflow.search_runs(experiment_names=["order-cost"], output_format="list")[0]
    file = script.read_file(made_up)
    assert run.info.run_name == "made up" and run.data.tags["fingerprint"] == file["tests"]["fingerprint"]
    assert run.data.metrics["august to october.broker known.all.error"] == file["tests"]["august to october"]["broker known"]["all"]["error"]
    assert [f.path for f in mlflow.MlflowClient().list_artifacts(run.info.run_id)] == ["model.json"]


# ---- the parts of the script
@pytest.mark.parametrize("report, app", [("AAPL", "AAPL"), ("BRK.B", "BRK.B"), ("BAC-L", "BAC.PRL"), ("TY-", "TY.PR"), ("GME+", "GME.WS"),
                                         ("NE+.A", "NE.WS.A"), ("GFR-RT", "GFR.RT"), ("AAC.U", "AAC.U")])
def test_symbols_are_written_as_in_the_prices(report, app):
    assert script.app_symbol(report) == app


def test_only_filled_orders_that_took_the_price_at_once_are_read(tmp_path):
    write_report(tmp_path / "HOOD202609.zip", [
        report_line(), report_line(OrderType="LYNNN", Symbol="NA"), report_line(OrderType="LNNNN"), report_line(CvrdOrderExctdAwayQty=0),
        report_line(ExctdOrderAvgQuotSprd=0), report_line(AvgEffctvSprdPct="")])
    rows = script.read_report(tmp_path / "HOOD202609.zip")
    assert rows.symbol.tolist() == ["ABC", "NA"] and rows.market.tolist() == [1, 0] and set(rows.month) == {"202609"}
    first = rows.iloc[0]
    assert (first.value, first.shares) == (2000, 20)
    assert (first.quote_bps, first.cost_bps) == pytest.approx((5, 2))               # Half of $0.10 at $100, and half of 0.04%


def test_a_stock_is_described_as_in_the_app(monkeypatch, tmp_path):
    rng, days = np.random.default_rng(1), pd.bdate_range("2026-09-01", "2026-10-07")
    close = {"BUSY": rng.uniform(20, 30, len(days)), "FLAT": np.full(len(days), 5.0), "NEW": rng.uniform(20, 30, 5)}
    pd.DataFrame([{"symbol": s, "day": d, "high": c * (1 + (s != "FLAT") * rng.uniform(0, 0.05)), "low": c, "close": c, "volume": rng.integers(0, 3) * 1000.0 + i}
                  for s, prices in close.items() for i, (d, c) in enumerate(zip(days[-len(prices):], prices))]).to_parquet(tmp_path / "daily_bars.parquet")
    monkeypatch.setattr(script, "PRICES", tmp_path)
    bars = script.daily_bars()                                                                   # Without the days on which nothing was traded
    known = script.known_on_each_day(bars)
    for symbol, b in bars.groupby("symbol"):
        app = [Bar(datetime.combine(r.day.date(), time(), UTC), r.close, r.high, r.low, r.close, r.volume) for r in b.itertuples()]
        for r in known[known.symbol == symbol].itertuples():
            assert (r.dollar_volume, r.range_bps, r.days) == pytest.approx(daily_properties(app, r.day.date())), (symbol, r.day)
    assert len(known) == len(bars) - 3                                                           # Nothing is known on the first day of a stock
    october = script.known_in(known, "202610")
    assert october.range_bps["FLAT"] == pytest.approx(10) and october.dollar_volume["BUSY"] == pytest.approx(
        np.exp(np.log(known[(known.symbol == "BUSY") & (known.day >= "2026-10-01")].dollar_volume).mean()))


def test_the_model_learns_that_new_listings_are_wider_than_old_stocks_with_the_same_trading():
    """Made up: 600 old stocks, and 60 new listings with spreads twice as wide."""
    pytest.importorskip("sklearn")
    rng, n = np.random.default_rng(3), 660
    x = pd.DataFrame({"month": "202609", "symbol": [f"S{i}" for i in range(n)], "orders": 100, "stock_orders": 100, "price": 50.0, "days": np.where(np.arange(n) < 60, 5, 20),
                      "log_dollar_volume": rng.uniform(14, 21, n), "log_range_bps": rng.uniform(4, 6.5, n)})
    x["real_quote_bps"] = true_half_spread(x.price, np.exp(x.log_dollar_volume), np.exp(x.log_range_bps)) * np.where(x.days < 20, 2, 1)
    spread = SpreadModel({"spread": script.learn_spread(x, x[x.days < 20].assign(first_days=5))})
    price, volume, daily_range = np.full(100, 50.0), np.exp(rng.uniform(15, 20, 100)), np.exp(rng.uniform(4.5, 6, 100))
    old, new = (spread.bps(price, volume, daily_range, np.full(100, days)) for days in (20, 5))
    assert np.median(new / old) == pytest.approx(2, rel=0.15)
    assert np.median(np.abs(old / true_half_spread(price, volume, daily_range) - 1)) < 0.1


def test_only_stocks_that_really_trade_are_new():
    days = pd.bdate_range("2026-08-03", "2026-10-30")
    first = {"OLD": days, "NEW": days[days >= "2026-09-14"], "RARE": days[days >= "2026-09-14"][::5], "LATE": days[days >= "2026-10-20"]}
    bars = pd.DataFrame([{"symbol": s, "day": d} for s, d_s in first.items() for d in d_s])
    assert script.first_listed(bars, ["202609", "202610"]).to_dict() == {"NEW": "202609", "LATE": "202610"}


def test_the_error_line_covers_nine_of_ten_orders_in_narrow_and_wide_spreads():
    rng = np.random.default_rng(0)
    quote, orders = np.exp(rng.uniform(-1, 6, 30_000)), rng.integers(1, 100, 30_000)
    cost = quote * rng.uniform(-0.1, 1, 30_000)
    error = np.abs(rng.normal(0, 0.05 + 0.2 * quote + 0.3 * np.maximum(cost, 0)))
    line = script.error_line(error, quote, cost, orders)
    for q, c in ((0.5, 0.1), (10, 5), (10, 0), (300, 200)):
        assert script.on_line(line, q, c) == pytest.approx(1.645 * (0.05 + 0.2 * q + 0.3 * c), rel=0.12)         # 9 of 10 values lie within 1.645 deviations
    inside = error <= script.on_line(line, quote, cost)
    assert all(np.average(inside[m], weights=orders[m]) == pytest.approx(0.9, abs=0.02) for m in (quote < 1, (quote > 5) & (quote < 20), quote > 200))


def test_errors_of_single_stocks_even_out_in_a_basket():
    rng, n = np.random.default_rng(0), 400
    x = pd.DataFrame({"month": "202609", "firm": "HOOD", "symbol": [f"S{i}" for i in range(n)], "orders": rng.integers(20, 500, n), "quote_bps": 10.0, "cost": 4.0,
                      "real": 9 + rng.normal(0, 3, n)})                                          # All are 5 bps too low, and each stock is off by 3 more
    error = script.baskets(x).eval("real - cost")
    assert len(error) == 20 and error.mean() == pytest.approx(5, abs=0.6) and error.std() < 1


def test_the_factor_of_the_size_compares_orders_in_the_same_stock():
    x = pd.DataFrame([{"month": "202609", "firm": firm, "symbol": s, "market": 1, "value": value, "orders": 30, "dollar_volume": 5e7, "range_bps": 300.0, "level": dear}
                      for firm, dear in (("HOOD", 9.0), ("FIBS", 1.0)) for s in "ABC" for value in (3_000.0, 80_000.0, 700_000.0)])
    x["real"] = x.level + 0.4 * script.root_law(x) * (x.value > 10_000)
    assert script.size_factor(x) == pytest.approx(0.4) == script.size_factor(x, 50_000, 200_000)
    assert script.size_factor(x[x.value < 10_000]) == 0                                          # No large orders, so there is nothing to learn from
    assert script.impact(x, 0.4)[:3] == pytest.approx([0, 0.4 * np.log(8) / np.log(50) * script.root_law(x)[1], 0.4 * script.root_law(x)[2]])


def test_scikit_learn_is_asked_for_when_it_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "sklearn.ensemble", None)
    with pytest.raises(script.AppError, match="requirements-mlops.lock"):
        script._regressor(script.COST_SETTINGS)


# ---- the finished file. It is not in Git, so other computers skip this
@pytest.fixture(scope="module")
def real():
    if not REAL.exists():
        pytest.skip("this computer has no trained model")
    return json.loads(REAL.read_text(encoding="utf-8"))


def costs(model: OrderCostModel, price: float, dollar_volume: float, range_bps: float, value: float, **more) -> dict[str | None, float]:
    stock = model.stock(price, dollar_volume, range_bps)
    return {name: model.expected_cost(stock, value, value / price, broker=name, **more).bps for name in (None, *(n for n, _ in script.BROKERS.values()))}


def test_the_finished_model_gives_sensible_costs(real):
    model = OrderCostModel(real, PATTERN)
    assert {b["name"] for b in real["brokers"].values()} == {name for name, _ in script.BROKERS.values()}
    busy, quiet = costs(model, 340, 1e10, 200, 5_000), costs(model, 8, 50_000, 400, 5_000)      # Like Apple, and like a small company
    assert all(-0.5 < c < 2 for c in busy.values()) and quiet[None] > 20 * busy[None]
    assert costs(model, 340, 1e10, 200, 3_000_000)[None] > busy[None] and costs(model, 8, 2e6, 400, 300_000)[None] > costs(model, 8, 2e6, 400, 5_000)[None]
    assert busy["Fidelity"] < busy["Webull"] and quiet["Fidelity"] < quiet["Webull"]


def test_every_broker_is_found_by_its_name(real):
    model = OrderCostModel(real, PATTERN)
    expected = {"Robinhood Markets": "Robinhood", "FIDELITY": "Fidelity", "webull": "Webull", "Vanguard Brokerage": "Vanguard", "eToro USA": "eToro",
                "E*TRADE": "Morgan Stanley and E*TRADE", "etrade": "Morgan Stanley and E*TRADE", "Morgan Stanley": "Morgan Stanley and E*TRADE",
                "SoFi": "SoFi", "Public.com": "Public", "tastytrade": "tastytrade", "Cash App Investing": "Cash App",
                **dict.fromkeys(["Freetrade", "Pre-Trade Desk", "Sofia Brokers", "Public Bank", "Charles Schwab", "Interactive Brokers", ""])}
    stock = model.stock(250, 1e10, 200)
    assert {text: model.expected_cost(stock, 5_000, 20, broker=text).broker for text in expected} == expected


def test_nothing_was_changed_after_the_final_test(real):
    assert real["version"] == "order-cost-2" and real["tests"]["fingerprint"] == script.fingerprint(real)
    assert real["tests"]["november"]["broker known"]["all"]["orders"] > 1_000_000
