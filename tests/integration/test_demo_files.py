"""The demo files in data/samples: they can be imported, the offline prices belong to them, and the analysis finds the stories of SOURCES.md.

Git has neither the file with the prices nor the trained cost model. In a new copy of the project, and on GitHub, the tests that need them are skipped.
"""
import csv
import importlib.util
import json
import re
import sys
import zipfile
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from statistics import mean, median
from types import SimpleNamespace

import pytest
import yaml
from sqlalchemy import text

from trade_performer.application.ports.market_data import Interval
from trade_performer.application.use_cases.import_fix import ImportFix
from trade_performer.application.use_cases.import_trades import ImportTrades
from trade_performer.application.use_cases.read_run import load_run
from trade_performer.application.use_cases.run_analysis import RunAnalysis
from trade_performer.domain.algorithms import ALGORITHMS
from trade_performer.domain.config import AnalysisConfig
from trade_performer.domain.enums import (
    ExecutionState,
    ExecutionType,
    FindingType,
    FixStatus,
    ImportProfile,
    MarketSession,
    OrderStatus,
    PnlBasis,
    Regime,
    SourceFormat,
    TradeStatus,
)
from trade_performer.domain.policies.validation import RowRules
from trade_performer.domain.services.findings import FindingContext, evaluate
from trade_performer.domain.services.sessions import MINUTE
from trade_performer.domain.symbols import canonical_symbol
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.ingestion.fix_parser import parse_log
from trade_performer.infrastructure.ingestion.tabular import suggest_mapping
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.market_data.sources import PACK, SampleFileSource
from trade_performer.infrastructure.models.order_cost_files import load_order_cost_model
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence.repository import SqlBarCache
from trade_performer.infrastructure.persistence.tables import Base

SAMPLES, MARKET = ROOT / "data" / "samples", ROOT / "data" / "samples" / "market"
NEW = {"SPCX": date(2026, 6, 12), "CBRS": date(2026, 5, 14), "ANT": date(2026, 11, 19)}             # First days of trading
pytestmark = pytest.mark.db

spec = importlib.util.spec_from_file_location("make_demo_data", ROOT / "scripts" / "make_demo_data.py")
sys.modules["make_demo_data"] = make = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make)


def load(db, clock, session_id, name, fmt=SourceFormat.CSV, tz="America/New_York"):
    use_case, content = ImportTrades(db, clock), (SAMPLES / name).read_bytes()
    suggestion = suggest_mapping(use_case.read(content, fmt))
    preview = use_case.preview(session_id, name, content, fmt, suggestion.mapping, RowRules(suggestion.profile, tz))
    return preview, use_case.commit(session_id, preview, is_synthetic=True)


def analysis(db, clock):
    """With the offline prices and with the trained cost model, when they are installed."""
    router = MarketDataRouter([SampleFileSource(MARKET)], clock, SqlBarCache(db))
    return RunAnalysis(db, router, clock, AnalysisConfig(), load_order_cost_model(ROOT / "data" / "models" / "order_cost"))


@pytest.fixture(scope="module")
def plan():
    return {o.id: o for o in make.read_plan()}


@pytest.fixture(scope="module")
def prices():
    if not (MARKET / PACK).is_file():
        pytest.skip("The offline prices are not installed. scripts/prepare_sample_market_data.py makes them")
    return SampleFileSource(MARKET)


@pytest.fixture(scope="module")
def demo(_database, clock, plan):
    """The main file, imported and analysed once for all tests."""
    with _database.engine.begin() as c:
        c.execute(text(f"TRUNCATE {', '.join(x.name for x in Base.metadata.sorted_tables)} CASCADE"))
    with _database.session() as s:
        session_id = repo.create_session(s, repo.ensure_user(s, "tester", "USER").user_id, "demo").session_id
    _, summary = load(_database, clock, session_id, "demo_executions.csv")
    run = analysis(_database, clock).execute(session_id)
    view = load_run(_database, session_id, run.run_id)
    return SimpleNamespace(
        summary=summary, run=run, model=view.run.parameters["order_cost_model"], measures=view.trade_metrics,
        closed=[x for x in run.trades if x.status is TradeStatus.CLOSED], scenario={x.trade_id: plan[x.first.order_id].scenario for x in run.trades})


def result(run, name, group_by=None, group_value=None):
    return next(x for x in run.metrics if (x.metric_name, x.group_by, x.group_value) == (name, group_by, group_value))


def average(trades):
    return mean(float(x.net_pnl) for x in trades)


def after_open(clock, trade):
    return (trade.entry_at - clock.hours(trade.entry_trade_date)[0]) / MINUTE


# ---- the files
def test_the_files_come_from_the_list_of_orders(plan, tmp_path):
    make.write_files(list(plan.values()), tmp_path)
    for name in ("demo_executions.csv", "demo_with_errors.csv", "demo_round_trips.json", "demo_orders.fix"):
        assert (tmp_path / name).read_text(encoding="utf-8") == (SAMPLES / name).read_text(encoding="utf-8"), name     # Git may change the line ends


def test_the_main_file_is_large_and_complete(demo):
    rows = len((SAMPLES / "demo_executions.csv").read_text(encoding="utf-8").splitlines()) - 1
    assert (demo.summary.accepted, demo.summary.rejected, demo.summary.duplicates) == (rows, 0, 0) and rows > 900
    months = Counter(x.exit_trade_date.month for x in demo.closed)
    assert set(months) == {8, 9, 10, 11, 12} and min(months.values()) >= 45 and 300 <= len(demo.closed) <= 450
    assert len(demo.run.trades) - len(demo.closed) == 8 and len({x.symbol for x in demo.run.trades}) >= 60
    assert demo.run.basis is PnlBasis.NET and not any(w.startswith("UNMATCHED_SELL") for w in demo.run.warnings)
    assert {x.broker for x in demo.run.trades} == {"DemoBroker A", "DemoBroker B", "DemoBroker C"}
    assert 40 <= result(demo.run, "win_rate").value <= 55                                             # Results like those of a real trader
    assert max(abs(x.net_pnl) for x in demo.closed) < 2500


def test_every_kind_of_stock_is_there(demo):
    assert {"BRK.B", "BF.B", "QQQ", "TLT", "ASML", "NVR", *NEW} <= {x.symbol for x in demo.run.trades}
    with open(SAMPLES / "demo_executions.csv", encoding="utf-8", newline="") as f:
        assert {"BRK.B", "BRK/B", "BF.B", "BF-B"} <= {r["symbol"] for r in csv.DictReader(f)}         # Brokers write share classes in different ways
    prices = {x.symbol: x.avg_entry for x in demo.run.trades}
    assert sum(p < 5 for p in prices.values()) >= 4 and max(prices.values()) == prices["NVR"] > 4000
    assert {x.quantity % 100 == 0 for x in demo.closed} == {True, False}                              # Round and odd lots


def test_every_situation_is_there(demo, clock):
    assert set(demo.scenario.values()) == {
        "", "built in steps", "closed in steps", "reversal", "resting limit order", "stop order", "sent before the open", "before the open",
        "after the close", "Fed day", "Fed decision", "short day", "held over a company report", "after a company report", "newly listed", "open",
        "open short", "open partly closed"}
    entries = Counter(x.entry_bucket for x in demo.closed)
    assert all(entries[x] >= 10 for x in (MarketSession.REGULAR_OPENING, MarketSession.REGULAR_MIDDAY, MarketSession.REGULAR_CLOSING))
    assert entries[MarketSession.PRE] >= 3 and any(x.exits[-1].execution.market_session is MarketSession.POST for x in demo.closed)
    fed_days, short_days = {date(2026, 9, 16), date(2026, 10, 28), date(2026, 12, 9)}, {date(2026, 11, 27), date(2026, 12, 24)}
    assert fed_days | short_days <= {x.entry_trade_date for x in demo.closed}
    assert any(x.exit_trade_date > x.entry_trade_date for x in demo.closed) and {x.direction.value for x in demo.closed} == {"LONG", "SHORT"}
    assert all(clock.hours(f.execution.trade_date) for x in demo.run.trades for f in x.entries + x.exits)     # Nothing on a day without trading


def test_rows_with_errors_and_finished_trades(db, clock, session_id):
    preview, summary = load(db, clock, session_id, "demo_with_errors.csv")
    assert (summary.accepted, summary.rejected, summary.duplicates) == (2, 4, 1)
    assert [r.errors[0].code for r in preview.rows if r.errors] == ["MISSING_FIELD", "NON_EQUITY", "INVALID_VALUE", "INVALID_VALUE"]
    preview, summary = load(db, clock, session_id, "demo_round_trips.json", SourceFormat.JSON, None)
    assert preview.rules.profile is ImportProfile.ROUND_TRIP and summary.accepted == 2


def test_the_fix_log(db, clock, session_id):
    content = (SAMPLES / "demo_orders.fix").read_bytes()
    r = ImportFix(db, clock).execute(session_id, "demo_orders.fix", content, is_synthetic=True)
    assert r.status_counts[FixStatus.REPLAY] == 1 and r.status_counts[FixStatus.BAD_CHECKSUM] == 1
    assert not r.warnings and not any(o.warnings for o in r.orders)
    orders = {o.root_cl_ord_id: o for o in r.orders}
    assert {k: o.status for k, o in orders.items() if k.startswith("F")} == {
        "F1": OrderStatus.FILLED, "F2": OrderStatus.FILLED, "F3": OrderStatus.FILLED, "F4": OrderStatus.FILLED, "F5": OrderStatus.REJECTED,
        "F6": OrderStatus.CANCELED, "F7": OrderStatus.FILLED}
    assert [e.state for e in orders["F3"].executions] == [ExecutionState.SUPERSEDED, ExecutionState.ACTIVE]
    assert [e.state for e in orders["F4"].executions] == [ExecutionState.CANCELLED, ExecutionState.ACTIVE]
    assert 0 < orders["F6"].cum_qty < orders["F6"].order_qty                                          # Cancelled after a part was filled

    large = [o for k, o in orders.items() if k.startswith("BL")]
    assert len(large) == 18 and {(o.status, o.execution_type, o.strategy_id) for o in large} == {(OrderStatus.FILLED, ExecutionType.ALGO, "BLOCK-5")}
    assert sum(len(o.executions) >= 10 for o in large) >= 14 and max(o.cum_qty * o.avg_price for o in large) > 2_000_000
    assert all(e.market_session.is_regular for o in large for e in o.executions)
    sent = [m for m in parse_log(content.decode()) if m.msg_type == "D" and m.get(847)]
    assert Counter(m.get(847) for m in sent) == dict.fromkeys(ALGORITHMS, 2)                          # Each algorithm of the ticket
    assert all(m.get(848) or m.get(168) for m in sent)                                                # Its settings, or at least the start time

    run = analysis(db, clock).execute(session_id)
    assert result(run, "trade_count").value == 12 and run.basis is PnlBasis.NET
    if load_run(db, session_id, run.run_id).run.parameters["order_cost_model"] and (MARKET / PACK).is_file():
        assert {"ALGO_ORDER", "LARGE_ORDER"} <= set(result(run, "excess_slippage_bps", "strategy", "BLOCK-5").warnings)


# ---- the offline prices
def test_the_offline_prices_belong_to_the_trades(demo, clock, prices):
    """Every stock has daily prices with volume, 60 trading days of them before its first trade when it was listed long enough, and minute prices on
    every day with a fill. No fill is far away from the market."""
    names = zipfile.ZipFile(MARKET / PACK).namelist()
    about = json.loads(zipfile.ZipFile(MARKET / PACK).read("about.json"))
    assert about["volume"] is True and about["daily_adjustment"] == "splits" and "CC0" in about["coverage"]
    fills = defaultdict(list)
    for x in demo.run.trades:
        fills[x.symbol] += [f.execution for f in x.entries + x.exits]
    assert {n.removesuffix("_1d.csv") for n in names if n.endswith("_1d.csv")} == set(fills)
    outside = lonely = 0
    for symbol, executions in fills.items():
        daily, bars = prices.stored(symbol, Interval.DAILY), defaultdict(list)
        before = [b for b in daily if b.start.date() < min(e.trade_date for e in executions)]
        assert all(b.volume > 0 for b in daily) and (len(before) >= 60 or daily[0].start.date() == NEW[symbol]), symbol
        for b in prices.stored(symbol, Interval.MINUTE):
            bars[clock.classify(b.start)[0]].append(b)
        assert all(clock.position(b.start) is not None and b.volume is not None for of_day in bars.values() for b in of_day), symbol
        assert all(bars[e.trade_date] for e in executions), symbol
        assert all(sum(x.volume for x in bars[b.start.date()]) <= b.volume for b in daily), symbol    # No minute has the volume of the whole day
        for e in (e for e in executions if e.market_session.is_regular):
            near = [b for b in bars[e.trade_date] if abs(b.start - e.executed_at) <= 8 * MINUTE]
            if not near:                                                                              # NVR and UFPT trade rarely
                lonely += 1
                continue
            low, high, price = float(min(b.low for b in near)), float(max(b.high for b in near)), float(e.price)
            assert low * 0.985 <= price <= high * 1.015, (symbol, e.executed_at, price, low, high)
            outside += not low * 0.999 <= price <= high * 1.001
    number = sum(map(len, fills.values()))
    assert outside < 0.03 * number and lonely < 0.01 * number, (outside, lonely, number)


def test_a_longer_bar_is_stored_under_its_last_minute(clock, plan, prices):
    """A price is never known too early: a bar of five minutes that starts at the open is complete only at 09:35."""
    seen = set()
    for symbol in sorted({canonical_symbol(o.symbol) for o in plan.values()}):
        days = defaultdict(list)
        for b in prices.stored(symbol, Interval.MINUTE):
            days[b.start.date()].append(int((b.start - clock.hours(b.start.date())[0]) / MINUTE))
        for minutes in days.values():
            step = min(b - a for a, b in zip(minutes, minutes[1:]))
            seen.add(step)
            assert step in (1, 2, 5) and all(m % step == step - 1 for m in minutes), symbol
    assert seen == {1, 2, 5}


def test_the_example_for_the_trade_ticket_fits_the_prices(prices):
    """The README tells people to enter this trade by hand: 100 DIS on 18 December 2026, from 10:00 to 10:45 in New York."""
    bars = {b.start: b for b in prices.stored("DIS", Interval.MINUTE)}
    for minute, price in ((datetime(2026, 12, 18, 15, 0, tzinfo=UTC), "127.68"), (datetime(2026, 12, 18, 15, 45, tzinfo=UTC), "128.89")):
        assert bars[minute].low <= Decimal(price) <= bars[minute].high


def test_the_questions_for_the_language_model_fit_the_prices(prices):
    """Otherwise a paid test asks for the cost of an order in a stock without prices, and learns nothing."""
    questions = yaml.safe_load((ROOT / "tests" / "evaluation" / "assistant_questions.yaml").read_text(encoding="utf-8"))
    symbols = {x for q in questions if q.get("states") or q["kind"] == "market" for x in re.findall(r"\b[A-Z]{2,5}\b", q["q"])}
    assert symbols == {"BOOT", "KO", "MSFT", "AAPL"} and all(prices.stored(x, i) for x in symbols for i in (Interval.DAILY, Interval.MINUTE))


def test_slippage_and_market_trend_are_known_in_every_month(demo, prices):
    for month in range(8, 13):
        known = [demo.measures[x.trade_id]["arrival_slippage_bps"].value is not None for x in demo.closed if x.exit_trade_date.month == month]
        assert mean(known) >= 0.9, month
    trends = [demo.run.regimes[x.trade_id] for x in demo.closed]
    assert {Regime.BULLISH, Regime.BEARISH, Regime.NEUTRAL} < {r.label for r in trends}
    without = [r for r in trends if r.label is Regime.UNAVAILABLE]
    assert without and {r.symbol for r in without} <= set(NEW)                                        # Real price jumps are not mistaken for splits


def test_the_sample_stays_small():
    assert sum(f.stat().st_size for f in SAMPLES.rglob("*") if f.is_file()) < 4_000_000


# ---- the stories
def test_only_the_strategies_really_differ(demo):
    groups = defaultdict(list)
    for x in demo.closed:
        groups[x.strategy_id].append(x)
    assert set(groups) == set(make.STORY) and average(groups["TREND-3"]) > 40 and average(groups["DISC"]) < 0
    assert max(groups, key=lambda name: average(groups[name])) == "TREND-3"
    chances = {name: result(demo.run, "group_difference_chance", name).value for name in ("strategy", "peak_hour", "broker", "direction")}
    assert chances.pop("strategy") < 1 and min(chances.values()) > 10, chances


def test_orb_loses_in_the_first_half_hour(demo, clock):
    trades = [x for x in demo.closed if x.strategy_id == "ORB-1"]
    early, later = ([x for x in trades if (after_open(clock, x) < 30) is first] for first in (True, False))
    assert min(len(early), len(later)) >= 25 and average(early) < -40 and average(later) > 15


def test_mr_got_worse_in_november(demo):
    trades = [x for x in demo.closed if x.strategy_id == "MR-2"]
    before, after = ([x for x in trades if (x.exit_trade_date.month >= 11) is late] for late in (False, True))
    assert average(before) > 15 and average(after) < -20 and min(len(before), len(after)) >= 30
    assert {f.strategy_id for f in demo.run.findings if f.finding_type is FindingType.POSSIBLE_DRIFT} == {"MR-2"}


def test_every_kind_of_finding_has_an_example(demo, clock, prices):
    kinds = Counter(f.finding_type for f in demo.run.findings)
    needed = {FindingType.RULE_VIOLATION, FindingType.NO_OPENING_TRADE, FindingType.OFF_MARKET_PRICE}   # Limits, which only the user can set, and wrong entries
    assert set(kinds) | {FindingType.HIGH_SLIPPAGE} == set(FindingType) - needed and (FindingType.HIGH_SLIPPAGE in kinds) is (demo.model is not None)
    assert {f.strategy_id for f in demo.run.findings if f.finding_type is FindingType.FALSE_SIGNAL_PATTERN} == {"ORB-1"}
    limits = {"max_loss_per_trade": 400, "max_position_value": 60_000, "allowed_sessions": ["REGULAR_OPENING", "REGULAR_MIDDAY"]}
    found, _ = evaluate(FindingContext(demo.run.trades, PnlBasis.NET, AnalysisConfig().override({"rules": limits}), clock, demo.run.regimes, {}))
    broken = [next(iter(f.rule_parameters)) for f in found if f.finding_type is FindingType.RULE_VIOLATION]
    assert set(broken) == set(limits) and len(broken) < 0.3 * len(demo.closed)


@pytest.fixture
def with_costs(demo, prices):
    if demo.model is None:
        pytest.skip("The trained cost model is not installed")
    return demo


def test_only_the_brokers_differ_in_their_costs(with_costs):
    """The whole run is within the normal range, and so is every strategy. The average hides that broker B is expensive and that C is better than usual."""
    def verdict(*group):
        return next(w for w in result(with_costs.run, "excess_slippage_bps", *group).warnings if w.endswith("_NORMAL"))
    assert [verdict("broker", f"DemoBroker {x}") for x in "ABC"] == ["WITHIN_NORMAL", "ABOVE_NORMAL", "BELOW_NORMAL"]
    assert {verdict(), *(verdict("strategy", name) for name in make.STORY)} == {"WITHIN_NORMAL"}
    paid, usual = (result(with_costs.run, name, "broker", "DemoBroker B").value for name in ("arrival_slippage_bps", "expected_cost_bps"))
    assert paid > 2 * usual


def test_orders_without_an_expected_cost_say_why(with_costs):
    texts = defaultdict(list)
    for x in with_costs.closed:
        measure = with_costs.measures[x.trade_id]["expected_cost_bps"]
        texts[with_costs.scenario[x.trade_id]].append("known" if measure.value is not None else " ".join(measure.warnings))
    for scenario, reason in (("resting limit order", "waited for its price"), ("stop order", "waited more than 5 minutes"),
                             ("sent before the open", "waited for the market to open"), ("before the open", "outside regular trading hours"),
                             ("after the close", "outside regular trading hours")):
        assert texts[scenario] and all(reason in x for x in texts[scenario]), (scenario, texts[scenario])
    assert mean(x == "known" for of_scenario in texts.values() for x in of_scenario) > 0.85


def test_a_new_stock_has_an_expected_cost_from_its_first_day_on(with_costs):
    """ANT was listed on 19 November 2026. The model calculates with the properties of a stock, so it does not need to know it."""
    trades = sorted((x for x in with_costs.closed if x.symbol == "ANT"), key=lambda x: x.entry_at)
    measures = [with_costs.measures[x.trade_id]["expected_cost_bps"] for x in trades]
    assert len(trades) >= 6 and trades[0].entry_trade_date == NEW["ANT"] and all(m.value > 0 for m in measures)
    assert "NEW_STOCK" in measures[0].warnings and "NEW_STOCK" not in measures[-1].warnings
    assert {with_costs.run.regimes[x.trade_id].label for x in trades} == {Regime.UNAVAILABLE}         # The market trend needs 60 trading days


def test_the_normal_range_is_wider_after_the_open(with_costs, clock):
    widths = defaultdict(list)
    for x in with_costs.closed:
        width = with_costs.measures[x.trade_id]["slippage_range_bps"].value
        if width is not None and x.strategy_id != "SWING-4":
            widths["early" if after_open(clock, x) < 30 else "midday" if after_open(clock, x) > 120 else "between"].append(float(width))
    assert median(widths["early"]) > 1.5 * median(widths["midday"])
