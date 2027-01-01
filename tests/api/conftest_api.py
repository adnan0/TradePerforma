"""The API as the browser sees it. The database is the test database, and the prices and the cost model are the small examples."""
import pytest
from starlette.testclient import TestClient

from trade_performer.api.protection import HEADER
from trade_performer.api.server import create_api
from trade_performer.bootstrap import build
from trade_performer.infrastructure.config.settings import ROOT, Settings

SAMPLES = ROOT / "tests" / "fixtures" / "samples"
ADDRESS = "http://localhost:8600"
OWN = {HEADER: "1", "origin": ADDRESS, "sec-fetch-site": "same-origin"}        # What the website sends


def make_settings(url, folder, **changes):
    places = {"market_sample_dir": SAMPLES / "market", "order_cost_path": ROOT / "tests" / "fixtures" / "order_cost"}
    return Settings(**{"database_url": url, "faiss_index_path": folder, **places, **changes})


@pytest.fixture
def app(db, tmp_path):
    return build(make_settings(db.engine.url.render_as_string(hide_password=False), tmp_path))


@pytest.fixture
def site_folder(tmp_path):
    """Stands in for the built website."""
    folder = tmp_path / "site"
    folder.mkdir()
    (folder / "index.html").write_text('<app-root ngCspNonce="CSP_NONCE"></app-root>', encoding="utf-8")
    (folder / "main-ABC123.js").write_text("1", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("private", encoding="utf-8")
    return folder


@pytest.fixture
def server(app, site_folder):
    return create_api(app, site_folder)


@pytest.fixture
def client(server):
    with TestClient(server, base_url=ADDRESS, headers=OWN) as c:
        yield c


@pytest.fixture
def session(client):
    return client.post("/api/sessions", json={"name": "Demo"}).json()["id"]
