from datetime import date
from decimal import Decimal as D

import pytest
from helpers import FIXTURES
from sqlalchemy import func, select

from trade_performer.application.errors import RepeatImport, WrongSession
from trade_performer.application.use_cases.import_fix import ImportFix
from trade_performer.application.use_cases.import_trades import ImportTrades
from trade_performer.application.use_cases.run_analysis import AnalysisFilter, RunAnalysis
from trade_performer.domain.enums import (
    ExecutionState,
    FixStatus,
    ImportProfile,
    OrderStatus,
    RecordStatus,
    SourceFormat,
)
from trade_performer.domain.policies.validation import RowRules
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.ingestion.tabular import suggest_mapping
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t

SAMPLES = ROOT / "data" / "samples"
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
