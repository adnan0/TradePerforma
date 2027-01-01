"""The website with its API on a test database that starts empty, for the browser tests. It never reads .env, so it has no keys and can pay for nothing."""
import argparse
import os
import subprocess
import sys
from pathlib import Path

import uvicorn
from dotenv import dotenv_values
from sqlalchemy import text

from trade_performer.api.server import create_api
from trade_performer.application.use_cases.import_trades import RowRules
from trade_performer.bootstrap import build
from trade_performer.domain.enums import SourceFormat
from trade_performer.infrastructure.config.settings import ROOT, Settings
from trade_performer.infrastructure.persistence.tables import Base

FIXTURES = ROOT / "tests" / "fixtures"


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--port", type=int, default=8611)
    options.add_argument("--samples", type=Path, default=FIXTURES / "samples", help="folder with the demo trades and the market prices")
    options.add_argument("--cost", type=Path, default=FIXTURES / "order_cost", help="folder of the cost model")
    chosen = options.parse_args()

    url = os.environ.get("TEST_DATABASE_URL") or dotenv_values(ROOT / ".env").get("TEST_DATABASE_URL")
    if not url or "test" not in url.rsplit("/", 1)[-1]:
        sys.exit("TEST_DATABASE_URL must name a database that contains 'test', because everything in it is deleted.")
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, check=True, env={**os.environ, "ALEMBIC_DATABASE_URL": url})

    Settings.model_config["env_file"] = None
    for key in ("DATABENTO_API_KEY", "TWELVE_DATA_API_KEY", "ALPACA_API_KEY", "ALPACA_SECRET_KEY", "LLM_API_KEY"):
        os.environ.pop(key, None)
    app = build(Settings(database_url=url, market_sample_dir=chosen.samples / "market", market_data_offline=True, order_cost_path=chosen.cost))
    with app.db.engine.begin() as c:
        c.execute(text(f"TRUNCATE {', '.join(t.name for t in Base.metadata.sorted_tables)} CASCADE"))

    session = app.sessions.create("Demo trades", False).session_id
    content = (chosen.samples / "demo_executions.csv").read_bytes()
    found = app.import_trades.suggest(app.import_trades.read(content, SourceFormat.CSV))
    rules = RowRules(found.profile, "America/New_York")
    app.import_trades.commit(session, app.import_trades.preview(session, "demo_executions.csv", content, SourceFormat.CSV, found.mapping, rules), is_synthetic=True)
    app.import_fix.execute(session, "demo_orders.fix", (chosen.samples / "demo_orders.fix").read_bytes(), is_synthetic=True)

    print(f"Ready at http://localhost:{chosen.port}", flush=True)
    uvicorn.run(create_api(app), host="127.0.0.1", port=chosen.port, log_level="warning", server_header=False)


if __name__ == "__main__":
    main()
