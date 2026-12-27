"""Shared fixtures. Tests that need a database use the separate test database and leave it empty."""
import os
import subprocess
import sys

import pytest
from dotenv import dotenv_values
from sqlalchemy import text

from trade_performer.domain.config import AnalysisConfig
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.infrastructure.config.settings import ROOT, Settings
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.market_data.sources import SampleFileSource
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence.database import Database
from trade_performer.infrastructure.persistence.repository import SqlBarCache
from trade_performer.infrastructure.persistence.tables import Base

SAMPLES = ROOT / "data" / "samples"


@pytest.fixture(autouse=True)
def _no_personal_settings(monkeypatch):
    """Tests never read .env, so they cannot use real keys or paid services. An empty environment value would not be enough: it falls back to .env."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for key in ("DATABENTO_API_KEY", "TWELVE_DATA_API_KEY", "ALPACA_API_KEY", "ALPACA_SECRET_KEY", "LLM_API_KEY"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(scope="session")
def clock():
    return SessionClock()


@pytest.fixture(scope="session")
def config():
    return AnalysisConfig()


@pytest.fixture(scope="session")
def _database():
    url = os.environ.get("TEST_DATABASE_URL") or dotenv_values(ROOT / ".env").get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    if "test" not in url.rsplit("/", 1)[-1]:
        pytest.exit("Refusing to run: TEST_DATABASE_URL must name a database that contains 'test'")
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, check=True, env={**os.environ, "ALEMBIC_DATABASE_URL": url})
    return Database(url)


@pytest.fixture
def db(_database):
    names = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with _database.engine.begin() as c:
        c.execute(text(f"TRUNCATE {names} CASCADE"))
    return _database


@pytest.fixture
def session_id(db):
    with db.session() as s:
        return repo.create_session(s, repo.ensure_user(s, "tester", "USER").user_id, "test").session_id


@pytest.fixture
def router(db, clock):
    return MarketDataRouter([SampleFileSource(SAMPLES / "market")], clock, SqlBarCache(db))


@pytest.fixture
def defaults():
    return AnalysisConfig()
