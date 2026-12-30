import csv
import gzip
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from helpers import FIXTURES
from sqlalchemy import delete, func, select

from trade_performer.application.errors import RepeatImport, WrongSession
from trade_performer.application.use_cases.blotter import Blotter
from trade_performer.application.use_cases.import_fix import ImportFix
from trade_performer.application.use_cases.import_trades import ImportTrades
from trade_performer.application.use_cases.read_run import load_run, trade_runs
from trade_performer.application.use_cases.run_analysis import (
    COSTS,
    GROUPS,
    QUALITY,
    QUALITY_GROUPS,
    AnalysisFilter,
    RunAnalysis,
)
from trade_performer.domain.enums import (
    ExecutionState,
    FixStatus,
    ImportProfile,
    OrderStatus,
    RecordStatus,
    SourceFormat,
)
from trade_performer.domain.policies.validation import RowRules
from trade_performer.domain.services.execution_quality import NO_PRICES, NO_VOLUME
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.ingestion.tabular import suggest_mapping
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.market_data.sources import SampleFileSource
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.repository import SqlBarCache

SAMPLES = ROOT / "tests" / "fixtures" / "samples"       # Fixed examples from January to March 2025, because their results are known
pytestmark = pytest.mark.db


def load(db, clock, session_id, path, fmt=SourceFormat.CSV, tz="America/New_York", **commit):
    use_case, content = ImportTrades(db, clock), path.read_bytes()
    suggestion = suggest_mapping(use_case.read(content, fmt))
    preview = use_case.preview(session_id, path.name, content, fmt, suggestion.mapping, RowRules(suggestion.profile, tz))
    return preview, use_case.commit(session_id, preview, **commit)


def value(result, name, group=None):
    return next(x.value for x in result.metrics if x.metric_name == name and x.group_value == group)


def test_gf01_from_file_to_stored_run(db, clock, session_id, defaults):
    _, summary = load(db, clock, session_id, FIXTURES / "gf01_executions.csv")
    assert (summary.accepted, summary.rejected, summary.duplicates) == (11, 0, 0)
    r = RunAnalysis(db, MarketDataRouter([], clock), clock, defaults).execute(session_id, starting_equity=D(10000))
    assert value(r, "expectancy_per_trade") == D("22.2") and value(r, "total_pnl") == 111
    assert value(r, "arrival_slippage_bps") is None and any(w.startswith("DATA_UNAVAILABLE") for w in r.warnings)
    with db.session() as s:
        stored = s.scalar(select(t.ExecutionMetric).where(t.ExecutionMetric.run_id == r.run_id, t.ExecutionMetric.trade_id.is_(None),
                                                          t.ExecutionMetric.metric_name == "expectancy_per_trade", t.ExecutionMetric.group_by.is_(None)))
        assert stored.value == D("22.2") and stored.sample_size == 5
        assert repo.get_run(s, r.run_id, session_id).parameters["config"]["regime"]["sma_slow"] == 50


def test_repeat_import_and_confirmed_duplicates(db, clock, session_id):
    path = FIXTURES / "gf01_executions.csv"
    load(db, clock, session_id, path)
    with pytest.raises(RepeatImport):
        load(db, clock, session_id, path)
    _, second = load(db, clock, session_id, path, confirm_repeat=True)
    assert (second.accepted, second.duplicates) == (0, 11)


def test_row_errors_do_not_block_valid_rows(db, clock, session_id):
    preview, summary = load(db, clock, session_id, SAMPLES / "demo_with_errors.csv")
    assert (summary.accepted, summary.rejected, summary.duplicates) == (1, 4, 1)
    assert [r.errors[0].code for r in preview.rows if r.errors] == ["MISSING_FIELD", "NON_EQUITY", "INVALID_VALUE", "INVALID_VALUE"]


def test_candidate_duplicate_waits_for_the_user(db, clock, session_id, tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("symbol,side,quantity,price,executed_at\n" + "X,BUY,1,10,2026-12-14 10:00:00\n" * 2)
    preview, summary = load(db, clock, session_id, f)
    assert preview.count(RecordStatus.CANDIDATE) == 1 and summary.accepted == 1


def test_round_trip_json(db, clock, session_id, router, defaults):
    preview, summary = load(db, clock, session_id, SAMPLES / "demo_round_trips.json", SourceFormat.JSON, None)
    assert preview.rules.profile is ImportProfile.ROUND_TRIP and summary.accepted == 2
    assert value(RunAnalysis(db, router, clock, defaults).execute(session_id), "trade_count") == 2


def test_demo_run_uses_and_caches_market_data(db, clock, session_id, router, defaults):
    load(db, clock, session_id, SAMPLES / "demo_executions.csv", is_synthetic=True)
    use_case = RunAnalysis(db, router, clock, defaults)
    first = use_case.execute(session_id)
    assert value(first, "trade_count") == 100
    for name in ("arrival_slippage_bps", "efficiency_score", "regime_alignment_rate"):
        assert value(first, name) is not None
    assert first.findings and {p.provider for p in first.provenance} == {"Offline sample"}
    total = value(first, "total_pnl")
    assert sum(x.value for x in first.metrics if x.metric_name == "total_pnl" and x.group_by == "strategy") == total

    router.sources[0].fetch = lambda request: pytest.fail("The second run must use the cache")
    second = use_case.execute(session_id)
    assert [(x.metric_name, x.group_value, x.value) for x in second.metrics] == [(x.metric_name, x.group_value, x.value) for x in first.metrics]

    part = use_case.execute(session_id, filters=AnalysisFilter(start=date(2025, 2, 1), strategies=("ORB-1",)))
    assert 0 < value(part, "trade_count") < value(first, "trade_count", "ORB-1")


def test_a_run_compares_slippage_with_the_expected_cost(db, clock, session_id, router, defaults, order_cost):
    load(db, clock, session_id, SAMPLES / "demo_executions.csv", is_synthetic=True)
    run = RunAnalysis(db, router, clock, defaults, order_cost).execute(session_id)
    view = load_run(db, session_id, run.run_id)
    assert view.run.formula_version == "1.2" and view.run.parameters["order_cost_model"] == order_cost.versions
    with_both = [x for x in run.trades if view.trade_metrics[x.trade_id]["excess_slippage_bps"].value is not None]
    assert 90 < len(with_both) < 100                                                     # Some limit orders of the demo waited for their price

    groups = [(None, None, lambda x: True)] + [(g, v, lambda x, g=g, v=v: GROUPS[g](x) == v) for g in QUALITY_GROUPS for v in view.groups(g) if v]
    assert {g for g, _, _ in groups} == {None, "broker", "strategy", "session", "execution_type", "peak_hour"}
    for group_by, group_value, belongs in groups:
        stored = {name: next(x for x in view.metrics if (x.metric_name, x.group_by, x.group_value) == (name, group_by, group_value)) for name in COSTS}
        inside = [(view.trade_metrics[x.trade_id], x.quantity * x.avg_entry) for x in with_both if belongs(x)]
        total = sum(value for _, value in inside)
        cost, width, excess, usd = (stored[name].value for name in COSTS)

        def average(name, inside=inside, total=total):
            return sum(measures[name].value * value for measures, value in inside) / total
        # All four cover the same trades, and the slippage of these trades is the expected cost plus the difference
        assert {x.sample_size for x in stored.values()} == {len(inside)} and cost == pytest.approx(average("expected_cost_bps"), abs=D("0.00001"))
        assert cost + excess == pytest.approx(average("arrival_slippage_bps"), abs=D("0.00001"))
        assert usd == pytest.approx(sum(measures["excess_cost_usd"].value for measures, _ in inside), abs=D("0.001"))
        verdicts = [w for w in stored["excess_slippage_bps"].warnings if w.endswith("_NORMAL")]
        assert verdicts == ["WITHIN_NORMAL" if abs(excess) <= width else "ABOVE_NORMAL" if excess > 0 else "BELOW_NORMAL"]
        assert not any(w.endswith("_NORMAL") for name in COSTS if name != "excess_slippage_bps" for w in stored[name].warnings)
        assert all(("PARTIAL_COVERAGE" in x.warnings) == (len(inside) < sum(belongs(x) for x in run.trades)) for x in stored.values())
        assert stored["expected_cost_bps"].benchmark == "ten US brokers, August to October 2026" and "OTHER_PERIOD" in stored["expected_cost_bps"].warnings       # 2025
    assert next(x for x in view.metrics if x.metric_name == "slippage_score" and x.group_by is None).warnings == ["FIXED_SCALE"]      # For the trades without a range
    dollars = {g: [x.value for x in view.metrics if (x.metric_name, x.group_by) == ("excess_cost_usd", g) and x.value is not None] for g in (None, *QUALITY_GROUPS)}
    assert all(GROUPS[g](x) is not None for g in QUALITY_GROUPS for x in run.trades)     # Every trade is in one group of each kind, so the groups add up to the run
    assert all(len(dollars[g]) > 1 and sum(dollars[g]) == pytest.approx(dollars[None][0], abs=D("0.001")) for g in QUALITY_GROUPS)

    chances = {x.group_by: x for x in view.metrics if x.metric_name == "group_difference_chance"}
    assert set(chances) == {*GROUPS, "regime", "strategy_regime"} and all(0 < x.value <= 100 and x.group_value is None for x in chances.values())
    assert None in view.groups("broker") and chances["broker"].sample_size == 100


def write_prices(folder, symbol, minutes, days, volume=1_000):
    """A stock at 100 USD that goes to 101 and to 99 on every day, on the first one in the second and in the third minute. `minutes`: the first one in UTC, and
    how many. `volume`: shares in a minute, and a thousand times as many in a day. None: the source does not say."""
    first, count = minutes
    rows = [(first + timedelta(minutes=i), 100, *[{1: 101, 2: 99}.get(i, 100)] * 3, volume) for i in range(count)]
    for path, lines in ((folder / f"{symbol}_1m.csv.gz", [(at.isoformat(), *x) for at, *x in rows]),
                        (folder / f"{symbol}_1d.csv", [(day, 100, 101, 99, 100, volume and volume * 1_000) for day in days])):
        with (gzip.open if path.suffix == ".gz" else open)(path, "wt", encoding="utf-8", newline="") as f:
            csv.writer(f).writerows([("time", "open", "high", "low", "close", "volume"), *lines])


def test_a_new_stock_has_an_expected_cost_from_its_first_day_on(db, clock, session_id, defaults, order_cost, tmp_path):
    """NEWCO starts to trade at 11:00 on 14 December. MUTE has daily prices without trading volume. NODAYS has only one-minute prices, also without volume."""
    start, week = datetime(2026, 12, 14, 16, tzinfo=UTC), [date(2026, 12, d) for d in (14, 15, 16, 17, 18, 21, 22)]
    write_prices(tmp_path, "NEWCO", (start, 300), week)
    write_prices(tmp_path, "MUTE", (start, 300), [date(2026, 12, 11), *week], None)
    write_prices(tmp_path, "NODAYS", (start, 300), [], None)
    lines = ["symbol,side,quantity,price,executed_at,order_time,order_id,strategy_id"]
    for name, symbol, day, *times in (("first minutes", "NEWCO", 14, "11:09:59", "11:15:00"), ("first day", "NEWCO", 14, "11:39:00", "12:30:00"),
                                      ("two days", "NEWCO", 16, "12:00:00", "12:30:00"), ("five days", "NEWCO", 21, "12:00:00", "12:30:00"),
                                      ("no volume", "MUTE", 14, "12:00:00", "12:30:00"), ("no days", "NODAYS", 14, "12:00:00", "12:30:00")):
        lines += [f"{symbol},{side},100,{price},2026-12-{day} {at[:-2]}59,2026-12-{day} {at},{name} {side},{name}" for side, price, at in zip(("BUY", "SELL"), (100, 102), times)]
    (tmp_path / "trades.csv").write_text("\n".join(lines) + "\n")
    _, summary = load(db, clock, session_id, tmp_path / "trades.csv")
    assert summary.accepted == 12
    use_case = RunAnalysis(db, MarketDataRouter([SampleFileSource(tmp_path)], clock, SqlBarCache(db)), clock, defaults, order_cost)

    def costs(run):
        view = load_run(db, session_id, run.run_id)
        return {x.strategy_id: (view.trade_metrics[x.trade_id]["expected_cost_bps"].value, tuple(view.trade_metrics[x.trade_id]["expected_cost_bps"].warnings)) for x in run.trades}
    # Half of the spread is 5 bps with 100 million USD a day, and 40 bps with the 3.9 million of the first 39 minutes. An order pays 3/6 of it, x 0.9 around noon
    first, usual = D("18"), D("2.25")
    expected = {"first minutes": (None, (NO_PRICES,)), "first day": (first, ("NEW_STOCK",)), "two days": (usual, ("NEW_STOCK",)), "five days": (usual, ()),
                "no volume": (None, (NO_VOLUME,)), "no days": (None, (NO_PRICES,))}
    assert costs(use_case.execute(session_id)) == expected and costs(use_case.execute(session_id)) == expected          # From the files, then from the database

    stocks = {row.trade.strategy_id: use_case.one_trade(row.trade).stock for row in Blotter(db, clock).rows(session_id)}
    assert {name for name, stock in stocks.items() if stock is None} == {"first minutes", "no volume", "no days"}
    first, two = stocks["first day"], stocks["two days"]
    assert (first.price, first.dollar_volume, first.range_bps, first.days) == (101, 3_900_000, pytest.approx(200), 0)
    assert (two.price, two.dollar_volume, two.range_bps, two.days) == (101, 100_000_000, pytest.approx(200), 2) and stocks["five days"].days == 5


def test_a_shorter_market_trend_does_not_change_the_expected_cost(db, clock, session_id, router, defaults, order_cost):
    load(db, clock, session_id, SAMPLES / "demo_executions.csv", is_synthetic=True)
    use_case = RunAnalysis(db, router, clock, defaults, order_cost)
    short, usual = (use_case.execute(session_id, overrides=o) for o in ({"regime": {"lookback": 5}}, None))
    assert [value(short, name) for name in COSTS] == [value(usual, name) for name in COSTS] and value(usual, "expected_cost_bps") is not None
    assert {x.label for x in short.regimes.values()} != {x.label for x in usual.regimes.values()}


def test_a_run_without_the_model_has_the_measures_without_values(db, clock, session_id, router, defaults):
    load(db, clock, session_id, SAMPLES / "demo_executions.csv", is_synthetic=True)
    run = RunAnalysis(db, router, clock, defaults).execute(session_id)
    view = load_run(db, session_id, run.run_id)
    of_run = {x.metric_name: x for x in view.metrics if x.group_by is None}
    assert all((of_run[name].value, of_run[name].status, of_run[name].sample_size) == (None, "UNAVAILABLE", 0) for name in COSTS)
    assert of_run["slippage_score"].value is not None and of_run["slippage_score"].warnings == ["FIXED_SCALE"] and view.run.parameters["order_cost_model"] is None
    assert {tuple(x["expected_cost_bps"].warnings) for x in view.trade_metrics.values()} == {("The order cost model is not installed",)}


def test_a_run_from_before_the_expected_cost_can_still_be_used(db, clock, session_id, router, defaults, order_cost):
    """It has an older formula version, none of the new measures, and nothing about a cost model. Its figures stay as they are."""
    load(db, clock, session_id, SAMPLES / "demo_executions.csv", is_synthetic=True)
    use_case, k = RunAnalysis(db, router, clock, defaults, order_cost), t.ExecutionMetric
    old = use_case.execute(session_id)
    with db.session() as s:
        s.execute(delete(k).where(k.run_id == old.run_id, k.metric_name.in_((*COSTS, "group_difference_chance"))))
        s.execute(delete(k).where(k.run_id == old.run_id, k.metric_name.in_(QUALITY), k.group_by == "peak_hour"))
        row = s.get(t.AnalysisRun, old.run_id)
        row.formula_version, row.parameters = "1.1", {name: x for name, x in row.parameters.items() if name != "order_cost_model"}

    def stored():
        view = load_run(db, session_id, old.run_id)
        return view, sorted((x.metric_name, x.group_by or "", x.group_value or "", str(x.trade_id), str(x.value), *x.warnings)
                            for x in [*view.metrics, *(m for of_trade in view.trade_metrics.values() for m in of_trade.values())])
    view, before = stored()
    assert view.metric("expected_cost_bps") is None and view.metric("arrival_slippage_bps").value is not None and len(view.series()) == 100
    assert view.groups("peak_hour")["PEAK"]["trade_count"].value > 0 and "slippage_score" not in view.groups("peak_hour")["PEAK"]
    trades, still_open, results = use_case.one_symbol(session_id, old.run_id, "AAPL")
    assert next(x for x in results if x.metric_name == "trade_count").value == len(trades) > 0 and still_open == []
    assert any(x.metric_name == "group_difference_chance" for x in use_case.one_symbol(session_id, old.run_id, "AAPL", "broker")[2])
    use_case.execute(session_id)
    assert stored()[1] == before and sorted(x.formula_version for x in trade_runs(db, session_id)) == ["1.1", "1.2"]


def test_run_of_another_session_is_refused(db, clock, session_id, defaults):
    load(db, clock, session_id, FIXTURES / "gf01_executions.csv")
    r = RunAnalysis(db, MarketDataRouter([], clock), clock, defaults).execute(session_id)
    with db.session() as s:
        other = repo.create_session(s, repo.ensure_user(s, "tester", "USER").user_id, "other").session_id
        with pytest.raises(WrongSession):
            repo.get_run(s, r.run_id, other)


def test_demo_fix_log(db, clock, session_id, router, defaults):
    content = (SAMPLES / "demo_orders.fix").read_bytes()
    r = ImportFix(db, clock).execute(session_id, "demo_orders.fix", content, is_synthetic=True)
    assert r.status_counts[FixStatus.REPLAY] == 1 and r.status_counts[FixStatus.BAD_CHECKSUM] == 1
    orders = {o.root_cl_ord_id: o for o in r.orders}
    assert {k: o.status for k, o in orders.items()} == {"F1": OrderStatus.FILLED, "F2": OrderStatus.FILLED, "F3": OrderStatus.FILLED,
                                                      "F4": OrderStatus.FILLED, "F5": OrderStatus.REJECTED}
    assert [e.state for e in orders["F3"].executions] == [ExecutionState.SUPERSEDED, ExecutionState.ACTIVE]
    assert not r.warnings and not any(o.warnings for o in r.orders)
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(t.RawFixMessage)) == len(content.splitlines())
        assert s.scalar(select(t.RawFixMessage.raw_message).where(t.RawFixMessage.sequence_no == 1)) == content.decode().splitlines()[0]
    run = RunAnalysis(db, router, clock, defaults).execute(session_id)
    assert value(run, "trade_count") == 2
    with pytest.raises(RepeatImport):
        ImportFix(db, clock).execute(session_id, "again.fix", content)
    again = ImportFix(db, clock).execute(session_id, "again.fix", content, confirm_repeat=True)
    assert not again.orders or not any(o.executions for o in again.orders)
