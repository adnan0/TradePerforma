"""Migrations, sessions, transactions, and repeatable runs (T-FND-02, T-SES-01, T-SES-02, T-ING-05, T-AN-04, T-AN-05, T-AN-07)."""
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pytest
from helpers import FIXTURES
from sqlalchemy import create_engine, func, inspect, select, text
from test_import_and_run import SAMPLES, load, value

from trade_performer.application.errors import WrongSession
from trade_performer.application.ports.market_data import BarRequest, Interval
from trade_performer.application.use_cases.compare_event import FLAG, FeatureFlags
from trade_performer.application.use_cases.import_fix import ImportFix
from trade_performer.application.use_cases.read_run import load_run
from trade_performer.application.use_cases.run_analysis import RunAnalysis
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database
from trade_performer.infrastructure.persistence.repository import SqlBarCache

pytestmark = pytest.mark.db


def test_a_new_database_can_be_opened_in_two_windows_at_once(db):
    def user_of_the_other_window():
        with db.session() as s:
            return repo.ensure_user(s, "someone", "USER").user_id
    with ThreadPoolExecutor(1) as other_window:
        with db.session() as s:
            user = repo.ensure_user(s, "someone", "USER").user_id
            other = other_window.submit(user_of_the_other_window)
            with pytest.raises(TimeoutError):           # It waits, because the user is just being created
                other.result(timeout=0.5)
        assert other.result(timeout=10) == user

        assert FeatureFlags(db, True).is_enabled() and not FeatureFlags(db, False).is_enabled()     # Reading stores nothing
        with db.session() as s:
            s.add(t.FeatureSetting(setting_key=FLAG, boolean_value=False, updated_at=datetime.now(UTC), updated_by="maintainer"))
            s.flush()
            change = other_window.submit(FeatureFlags(db, False).set, True, True)
            with pytest.raises(TimeoutError):
                change.result(timeout=0.5)
        change.result(timeout=10)
    assert FeatureFlags(db, False).is_enabled()


def test_migrations_go_up_and_down_on_an_empty_database(db):
    url = db.engine.url.set(database="trade_performer_test_migrations")
    admin = create_engine(db.engine.url, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text("DROP DATABASE IF EXISTS trade_performer_test_migrations"))
        c.execute(text("CREATE DATABASE trade_performer_test_migrations"))
    engine = create_engine(url)
    try:
        def tables_after(*command):
            subprocess.run([sys.executable, "-m", "alembic", *command], cwd=ROOT, check=True, capture_output=True,
                           env={**os.environ, "ALEMBIC_DATABASE_URL": url.render_as_string(hide_password=False)})
            return set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert tables_after("upgrade", "head") == set(t.Base.metadata.tables)
        assert tables_after("downgrade", "base") == set()
    finally:
        engine.dispose()
        with admin.connect() as c:
            c.execute(text("DROP DATABASE trade_performer_test_migrations"))
        admin.dispose()


def test_results_survive_a_restart_and_a_new_run_changes_nothing(db, clock, session_id, router, defaults, order_cost):
    load(db, clock, session_id, SAMPLES / "demo_executions.csv")
    first = RunAnalysis(db, router, clock, defaults, order_cost).execute(session_id)

    def stored(database):
        v = load_run(database, session_id, first.run_id)
        return sorted((m.metric_name, m.group_by or "", m.group_value or "", m.value) for m in v.metrics if m.value is not None), len(v.trades), len(v.findings)
    before = stored(db)
    RunAnalysis(db, router, clock, defaults).execute(session_id, overrides={"regime": {"sma_slow": 60}})
    again = Database(db.engine.url.render_as_string(hide_password=False))           # A new connection, as after a restart
    assert stored(again) == before
    again.engine.dispose()


def test_failed_import_leaves_only_a_failed_entry(db, clock, session_id, monkeypatch):
    def broken(*args, **kw):
        raise RuntimeError("disk full")
    monkeypatch.setattr(repo, "add_executions", broken)
    with pytest.raises(RuntimeError):
        load(db, clock, session_id, FIXTURES / "gf01_executions.csv")
    with pytest.raises(RuntimeError):
        ImportFix(db, clock, 25).execute(session_id, "demo.fix", (ROOT / "tests/fixtures/samples/demo_orders.fix").read_bytes())
    with db.session() as s:
        assert [s.scalar(select(func.count()).select_from(x)) for x in (t.ImportRecord, t.ExecutionRow, t.RawFixMessage, t.FixOrderLifecycle)] == [0] * 4
        assert [(i.status, i.accepted_count) for i in repo.list_imports(s, session_id)] == [("FAILED", 0)] * 2
    monkeypatch.undo()
    assert load(db, clock, session_id, FIXTURES / "gf01_executions.csv")             # Not treated as a repeat of the failed one


def test_deleting_a_session_removes_its_data_and_nothing_else(db, clock, session_id, defaults):
    load(db, clock, session_id, FIXTURES / "gf01_executions.csv")
    with db.session() as s:
        owner = s.get(t.AnalysisSession, session_id).user_id
        other = repo.create_session(s, owner, "other").session_id
        stranger = repo.ensure_user(s, "stranger", "USER").user_id
    kept = load(db, clock, other, FIXTURES / "gf01_executions.csv")
    for one in (session_id, other):
        with db.session() as s:
            ids = [i.import_id for i in repo.list_imports(s, one)]
        RunAnalysis(db, MarketDataRouter([], clock), clock, defaults).execute(one, ids)
    with pytest.raises(WrongSession), db.session() as s:
        repo.delete_session(s, stranger, session_id)
    tables = (t.DataImport, t.ImportRecord, t.ExecutionRow, t.AnalysisRun, t.TradeRow, t.TradeExecution, t.ExecutionMetric)

    def counts():
        with db.session() as s:
            return [s.scalar(select(func.count()).select_from(x)) for x in tables]
    before = counts()
    with db.session() as s:
        repo.delete_session(s, owner, session_id)
    assert kept and counts() == [n // 2 for n in before] and min(before) >= 2
    with db.session() as s:
        assert [x.session_id for x in repo.list_sessions(s, owner)] == [other]


def test_peak_split_and_small_groups(db, clock, session_id, router, defaults):
    load(db, clock, session_id, SAMPLES / "demo_executions.csv")
    r = RunAnalysis(db, router, clock, defaults).execute(session_id)
    split = {x.group_value: x for x in r.metrics if x.metric_name == "trade_count" and x.group_by == "peak_hour"}
    assert set(split) == {"PEAK", "OFF_PEAK"} and sum(x.value for x in split.values()) == 100
    sessions = {x.group_value: x.value for x in r.metrics if x.metric_name == "trade_count" and x.group_by == "session"}
    assert split["PEAK"].value == sessions.get("REGULAR_OPENING", 0) + sessions.get("REGULAR_CLOSING", 0)
    both = {x.group_value: x.value for x in r.metrics if x.metric_name == "trade_count" and x.group_by == "strategy_regime"}
    assert sum(both.values()) == 100 and len(both) > 3 and all(k.split(" / ")[0] in ("ORB-1", "MR-2", "DISC") for k in both)
    small = [x for x in r.metrics if x.group_by and x.metric_name == "win_rate" and x.sample_size < defaults.sample.low_warning]
    assert small and all("LOW_SAMPLE" in x.warnings for x in small)
    assert value(r, "trade_count") == 100


def test_only_the_needed_bars_are_loaded_and_older_orders_still_find_theirs(db, clock, session_id, router, defaults, tmp_path):
    rows = ["symbol,side,quantity,price,executed_at,order_time,order_id",
            "AAPL,BUY,10,242,2025-01-07 15:00:00,2025-01-07 14:59:00,1", "AAPL,SELL,10,242,2025-01-07 15:30:00,2025-01-07 15:29:00,2",
            "AAPL,BUY,10,242,2025-01-08 15:00:00,2025-01-07 10:00:00,3", "AAPL,SELL,10,242,2025-01-08 15:30:00,2025-01-08 15:29:00,4"]
    path = tmp_path / "older_order.csv"
    path.write_text("\n".join(rows) + "\n")
    load(db, clock, session_id, path)
    use_case = RunAnalysis(db, router, clock, defaults)
    first, second = use_case.execute(session_id), use_case.execute(session_id)          # The first run also stores the whole days from the file
    minute = [{p.reference_id: len(p.bars) for p in r.provenance if p.interval.value == "1m"} for r in (first, second)]
    with db.session() as s:
        stored = dict(s.execute(select(t.MarketBar.reference_id, func.count()).group_by(t.MarketBar.reference_id)).all())
    assert minute[0] == minute[1] and all(stored[i] > 300 for i in minute[0]) and sum(minute[0].values()) < 0.7 * sum(stored[i] for i in minute[0])
    for r in (first, second):
        slippage = next(x for x in r.metrics if x.metric_name == "arrival_slippage_bps" and x.group_by is None)
        assert slippage.sample_size == 2
    assert [x.value for x in first.metrics] == [x.value for x in second.metrics]


def test_a_run_says_beforehand_which_prices_it_needs(db, clock, session_id, router, defaults, tmp_path, monkeypatch):
    """So that a provider can send many symbols with one request. A source that cannot do that is asked for each symbol, as before."""
    rows = ["symbol,side,quantity,price,executed_at,order_time,order_id",
            "AAPL,BUY,10,242,2025-01-07 15:00:00,2025-01-07 14:59:00,1", "AAPL,SELL,10,242,2025-01-08 15:30:00,2025-01-08 15:29:00,2",
            "MSFT,BUY,10,420,2025-01-08 15:00:00,2025-01-07 10:00:00,3", "MSFT,SELL,10,420,2025-01-08 15:30:00,2025-01-08 15:29:00,4"]
    path = tmp_path / "two_symbols.csv"
    path.write_text("\n".join(rows) + "\n")
    load(db, clock, session_id, path)
    asked = []
    monkeypatch.setattr(router, "prepare_minutes", lambda days: asked.append({day: set(symbols) for day, symbols in days.items()}), raising=False)
    monkeypatch.setattr(router, "prepare_daily", lambda periods, lookback: asked.append((dict(periods), lookback)), raising=False)
    first, second = date(2025, 1, 7), date(2025, 1, 8)
    prepared = RunAnalysis(db, router, clock, defaults).execute(session_id)
    assert asked == [({"AAPL": (first, first), "MSFT": (second, second)}, defaults.regime.lookback), {first: {"AAPL"}, second: {"AAPL", "MSFT"}}]
    monkeypatch.undo()
    assert value(RunAnalysis(db, router, clock, defaults).execute(session_id), "arrival_slippage_bps") == value(prepared, "arrival_slippage_bps") is not None


def test_the_cache_knows_which_requests_it_cannot_answer(db, router, clock):
    source, cache = router.sources[0], SqlBarCache(db)
    day = date(2025, 1, 7)
    router.minute_day("AAPL", day)
    router.daily_history("AAPL", day, day + timedelta(days=30), 20)
    start = datetime(2025, 1, 7, 15, tzinfo=UTC)
    requests = [BarRequest(symbol, interval, start + timedelta(days=d), start + timedelta(days=d, hours=h))
                for symbol in ("AAPL", "MSFT") for interval in Interval for d in (0, 1, 20, 200) for h in (1, 30)]
    missing = cache.missing(source, requests)
    assert missing == [r for r in requests if cache.find(source, r) is None] and 0 < len(missing) < len(requests) and cache.missing(source, []) == []


def test_all_parts_of_the_app_share_the_order_cost_model(monkeypatch):
    from trade_performer.bootstrap import build
    from trade_performer.infrastructure.config.settings import Settings
    settings = dict(_env_file=None, database_url="postgresql://u:p@h/d", market_data_offline=True)
    app, without = (build(Settings(**settings, order_cost_path=folder)) for folder in (FIXTURES / "order_cost", FIXTURES / "nothing_here"))
    assert app.order_cost.version == "order-cost-example" and app.run_analysis._order_cost is app.toolbox._costs is app.order_cost
    assert without.order_cost is without.run_analysis._order_cost is None


def test_database_login_is_not_an_administrator(db):
    from sqlalchemy import text
    with db.engine.connect() as c:
        role = c.execute(text("SELECT rolsuper, rolcreaterole, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one()
        other = c.execute(text("SELECT has_database_privilege(current_user, d.datname, 'CONNECT') FROM pg_database d WHERE d.datname = 'trade_performer'")).scalar()
    assert not any(role) and not other
