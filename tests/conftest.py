"""Shared fixtures. Tests that need a database use the separate test database and leave it empty."""
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from dotenv import dotenv_values
from sqlalchemy import text

from trade_performer.domain.config import AnalysisConfig
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.infrastructure.config.settings import ROOT, Settings
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.market_data.sources import SampleFileSource
from trade_performer.infrastructure.models.order_cost_files import load_order_cost_model
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence.database import Database
from trade_performer.infrastructure.persistence.repository import SqlBarCache
from trade_performer.infrastructure.persistence.tables import Base

SAMPLES = ROOT / "tests" / "fixtures" / "samples"       # Fixed examples from January to March 2025, because their results are known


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
def order_cost():
    """A small invented cost model with round numbers, so that results can be checked by hand. It has nothing to do with the trained one."""
    model = load_order_cost_model(ROOT / "tests" / "fixtures" / "order_cost")
    assert model is not None
    return model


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


@pytest.fixture
def api():
    """Stands in for the Claude API on this computer and keeps every request. `answer`, `stop`, and `usage` set the reply.
    Each entry of `errors` is a status and a message for one request, or a number of seconds to wait before it is answered."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            server.requests.append((self.path, dict(self.headers), body))
            error = server.errors.pop(0) if server.errors else None
            if isinstance(error, tuple):
                return self.send(error[0], {"type": "error", "error": {"type": "api_error", "message": error[1]}})
            time.sleep(error or 0)
            stop, thinking = "end_turn", {"type": "thinking", "thinking": "", "signature": "x"}
            if "format" in body.get("output_config", {}):
                content = [{"type": "text", "text": '{"intent": "ANALYTICS", "clarification": null}'}]
            elif "tools" in body and "tool_result" not in json.dumps(body["messages"]):
                stop, content = server.plan_stop, [{"type": "tool_use", "id": "toolu_1", "name": "trade_efficiency_calculator", "input": {}}]
            elif "tools" in body:
                content = [{"type": "text", "text": "done"}]
            else:
                stop, content = server.stop, [{"type": "text", "text": server.answer}]
            self.send(200, {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "content": [thinking, *content],
                            "stop_reason": stop, "stop_sequence": None, "usage": server.usage})

        def send(self, status, body):
            reply = json.dumps(body).encode()
            with suppress(ConnectionError):             # The client may have stopped waiting
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.requests, server.errors, server.answer, server.stop, server.plan_stop = [], [], "Your win rate is 43.0% over 100 trades.", "end_turn", "tool_use"
    server.usage = {"input_tokens": 10, "output_tokens": 5}
    server.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()
