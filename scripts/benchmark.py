"""Time a full analysis on the reference dataset of NFR-PERF-001: 10,000 fills, 50 symbols, 250 trade dates, prices already cached.

Usage: python scripts/benchmark.py [scale]      (scale 0.1 uses a tenth of the fills)
Works in its own database on the test server and removes it afterwards. It uses the trained order cost model, or the small example of the tests without it.
The processor time is shown as well, because it depends less on what else the computer is doing.
"""
import os
import random
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from dotenv import dotenv_values
from sqlalchemy import create_engine, insert, text

from trade_performer.application.ports.market_data import Interval
from trade_performer.application.use_cases.run_analysis import RunAnalysis
from trade_performer.domain.config import AnalysisConfig
from trade_performer.domain.enums import ExecutionType, Side
from trade_performer.domain.models import Execution
from trade_performer.domain.services.sessions import POST_CLOSE, SessionClock
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.market_data.sources import midnight
from trade_performer.infrastructure.models.order_cost_files import load_order_cost_model
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database
from trade_performer.infrastructure.persistence.repository import SqlBarCache
from trade_performer.infrastructure.persistence.run_store import SqlRunStore
from trade_performer.infrastructure.persistence.trade_store import SqlTradeStore

NAME, SYMBOLS, DATES, LIMIT = "trade_performer_test_benchmark", 50, 250, 30


class CacheOnly:
    """Stands for a provider whose data is already stored. Fetching would mean that the cache failed."""
    provider, dataset = "Benchmark", "generated"

    def unsuitable(self, request):
        return None

    def fetch(self, request):
        raise AssertionError(f"not cached: {request}")


def fill_cache(db: Database, clock: SessionClock, days: list[date], used: set[tuple[str, date]], first_daily: date) -> int:
    refs, bars = [], 0
    now = datetime.now(UTC)

    def ref(symbol, interval, start, end):
        refs.append({"reference_id": uuid4(), "provider": CacheOnly.provider, "dataset": CacheOnly.dataset, "schema": "x", "symbol": symbol,
                     "interval": interval.value, "requested_start": start, "requested_end": end, "returned_start": start, "returned_end": end,
                     "adjustment_mode": "splits", "coverage_label": "generated", "display_allowed": True, "retrieved_at": now, "warnings": []})
        return refs[-1]["reference_id"]
    calendar = clock.sessions_between(first_daily, days[-1])
    plan = [(ref(s, Interval.DAILY, midnight(first_daily), midnight(days[-1] + timedelta(days=1))), [midnight(d) for d in calendar], 2_000_000)
            for s in sorted({s for s, _ in used})]
    for s, d in sorted(used):
        start, end = (datetime.combine(x, POST_CLOSE, clock.tz) for x in (d - timedelta(days=1), d))
        opening = datetime.combine(d, datetime.min.time(), clock.tz) + timedelta(hours=9, minutes=30)
        plan.append((ref(s, Interval.MINUTE, start, end), [opening + timedelta(minutes=i) for i in range(390)], 5_000))
    rng = random.Random(1)
    with db.engine.begin() as c:
        c.execute(insert(t.MarketDataReference), refs)
        with c.connection.cursor() as cur, cur.copy("COPY market_bars (reference_id, bar_start, open, high, low, close, volume) FROM STDIN") as copy:
            for reference_id, times, volume in plan:
                p = 100.0
                for at in times:
                    q = p * (1 + rng.gauss(0, 0.0005))
                    copy.write_row((reference_id, at, round(p, 2), round(max(p, q) + 0.02, 2), round(min(p, q) - 0.02, 2), round(q, 2), volume))
                    p, bars = q, bars + 1
        c.execute(text("ANALYZE market_bars"))
    return bars


def main(scale: float) -> int:
    url = os.environ.get("TEST_DATABASE_URL") or dotenv_values(ROOT / ".env")["TEST_DATABASE_URL"]
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    target = admin.url.set(database=NAME).render_as_string(hide_password=False)
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {NAME}"))
        c.execute(text(f"CREATE DATABASE {NAME}"))
    db = Database(target)
    try:
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, check=True, capture_output=True, env={**os.environ, "ALEMBIC_DATABASE_URL": target})
        clock, rng = SessionClock(), random.Random(2)
        days = clock.sessions_between(date(2025, 1, 2), date(2026, 6, 30))[:DATES]
        fills, used = [], set()
        for i in range(int(5000 * scale)):
            symbol, day = f"SYM{i % SYMBOLS}", rng.choice(days)
            entry = datetime.combine(day, datetime.min.time(), clock.tz) + timedelta(hours=10, minutes=rng.randrange(280), seconds=rng.randrange(60))
            common = {"quantity": Decimal(100), "fees": Decimal("0.5"), "broker": f"B{i % 3}", "strategy_id": f"S{i % 5}", "execution_type": ExecutionType.ALGO}
            for side, at in ((Side.BUY, entry), (Side.SELL, entry + timedelta(minutes=rng.randrange(1, 60)))):
                fills.append(clock.stamp(Execution(symbol=symbol, side=side, price=Decimal(str(round(100 + rng.gauss(0, 0.5), 2))), executed_at=at.astimezone(UTC),
                                                   order_time=at.astimezone(UTC), order_id=f"{i}{side}", exec_id=f"{i}{side}", **common)))
            used.add((symbol, day))
        start = time.perf_counter()
        bars = fill_cache(db, clock, days, used, clock.session_offset(days[0], -130))
        with db.session() as s:
            session_id = repo.create_session(s, repo.ensure_user(s, "benchmark", "USER").user_id, "benchmark").session_id
            row = t.DataImport(session_id=session_id, source_format="CSV", profile="EXECUTION", file_name="generated", file_hash="x", is_synthetic=True,
                               status="COMPLETED", accepted_count=len(fills), rejected_count=0, duplicate_count=0)
            s.add(row)
            s.flush()
            repo.add_executions(s, session_id, row.import_id, [(e, None, None) for e in fills])
        print(f"{len(fills)} fills, {len({s for s, _ in used})} symbols, {len({d for _, d in used})} dates, {bars:,} cached bars (prepared in {time.perf_counter() - start:.0f} s)")
        order_cost = load_order_cost_model(ROOT / "data/models/order_cost") or load_order_cost_model(ROOT / "tests/fixtures/order_cost")
        start, worked = time.perf_counter(), time.process_time()
        r = RunAnalysis(SqlTradeStore(db), SqlRunStore(db), MarketDataRouter([CacheOnly()], clock, SqlBarCache(db)), clock, AnalysisConfig(), order_cost).execute(session_id)
        took, worked = time.perf_counter() - start, time.process_time() - worked
        slippage, cost = (next(x.sample_size for x in r.metrics if x.metric_name == name and x.group_by is None) for name in ("arrival_slippage_bps", "expected_cost_bps"))
        print(f"Analysis took {took:.1f} s ({worked:.1f} s of processor time) for {len(r.trades)} trades, slippage known for {slippage}, expected cost for {cost} "
              f"({order_cost.version}). Limit {LIMIT} s: {'met' if took <= LIMIT else 'NOT met'}")
        return int(took > LIMIT)
    finally:
        db.engine.dispose()
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE {NAME}"))
        admin.dispose()


if __name__ == "__main__":
    sys.exit(main(float(sys.argv[1]) if len(sys.argv) > 1 else 1.0))
