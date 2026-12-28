"""Open the real pages with Streamlit's test runner. The database is the test database."""
import ast
import re

import pytest
from streamlit.testing.v1 import AppTest

from trade_performer.infrastructure.config import settings as settings_module
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.ui import common

pytestmark = pytest.mark.db
SAMPLES = ROOT / "data" / "samples"
PAGES = {p.stem[3:]: str(p) for p in (ROOT / "views").glob("*.py")}


@pytest.fixture
def app(db, monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", db.engine.url.render_as_string(hide_password=False))
    monkeypatch.setenv("FAISS_INDEX_PATH", str(tmp_path))
    monkeypatch.setenv("MARKET_SAMPLE_DIR", str(SAMPLES / "market"))
    monkeypatch.setenv("APP_ROLE", "user")
    settings_module.get_settings.cache_clear()
    common.get_app.clear()
    app = common.get_app()
    assert [x.provider for x in app.router.sources] == ["Offline sample"]
    yield app
    settings_module.get_settings.cache_clear()
    common.get_app.clear()


@pytest.fixture
def session_id(app):
    with app.db.session() as s:
        return repo.create_session(s, repo.ensure_user(s, common.LOCAL_USER, "USER").user_id, "Demo").session_id


def open_page(name, **state):
    at = AppTest.from_file(PAGES[name], default_timeout=30)
    for k, v in state.items():
        at.session_state[k] = v
    return at.run()


def texts(at):
    return " ".join(str(x.value) for kind in ("info", "warning", "error", "caption", "markdown") for x in getattr(at, kind))


def test_home_creates_a_session(app):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    assert not at.exception
    at.text_input[0].input("My review")
    at.button[0].click().run()
    assert not at.exception and at.sidebar.selectbox[0].options == ["My review"]


def test_session_is_deleted_only_after_confirmation(app, session_id):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    button = next(b for b in at.button if b.label == "Delete session")
    assert button.disabled
    next(c for c in at.checkbox if c.label.startswith("Yes, delete")).check().run()
    next(b for b in at.button if b.label == "Delete session").click().run()
    assert not at.exception and not at.sidebar.selectbox
    with app.db.session() as s:
        assert repo.list_sessions(s, repo.ensure_user(s, common.LOCAL_USER, "USER").user_id) == []


def test_empty_pages_explain_what_to_do(app, session_id):
    for name in PAGES:
        at = open_page(name)
        assert not at.exception, name
    assert "Import trades first" in texts(open_page("Analysis"))
    assert "turned off" in texts(open_page("Historical_Events"))
    app.flags.set(True, True)
    at = open_page("Historical_Events")
    assert not at.exception and "No event is active yet" in texts(at)


def test_import_analyse_and_ask(app, session_id):
    content = (SAMPLES / "demo_executions.csv").read_bytes()
    rows = str(len(content.splitlines()) - 1)
    at = open_page("Data_Import")
    at.file_uploader[0].upload("demo_executions.csv", content, "text/csv").run()
    assert not at.exception
    next(x for x in at.selectbox if x.label.startswith("Timezone")).select("America/New_York").run()
    next(b for b in at.button if b.label == "Validate file").click().run()
    assert at.metric[0].value == rows and at.metric[1].value == "0"
    next(b for b in at.button if b.label == "Import trades").click().run()
    assert not at.exception and f"Imported {rows} rows" in at.success[0].value

    at = open_page("Analysis")
    next(b for b in at.button if b.label == "Run analysis").click().run()
    assert not at.exception
    tiles = {m.label: m.value for m in at.metric}
    assert tiles["Win rate"].endswith("%") and tiles["Arrival slippage"].endswith("bps") and "N/A" not in tiles.values()
    assert "Demo data" in texts(at)

    at = open_page("Assistant")
    assert not at.exception and "LLM_PROVIDER" in texts(at) and not at.chat_input


def test_the_assistant_page_shows_its_cost_and_stops_at_the_limit(app, session_id, api, monkeypatch):
    for key, value in {"LLM_PROVIDER": "anthropic", "LLM_MODEL": "claude-opus-5-6", "LLM_API_KEY": "not-a-real-key", "LLM_BASE_URL": api.url, "LLM_DAILY_BUDGET": "0.05"}.items():
        monkeypatch.setenv(key, value)
    settings_module.get_settings.cache_clear()
    common.get_app.clear()
    api.usage, api.plan_stop = {"input_tokens": 5000, "output_tokens": 500}, "max_tokens"          # 0.03 for each request
    at = open_page("Assistant")
    assert not at.exception and r"today: \$0.00 of \$0.05" in at.sidebar.caption[0].value
    at.chat_input[0].set_value("What is my win rate?").run()
    assert not at.exception and r"today: \$0.06 of \$0.05" in at.sidebar.caption[0].value and len(api.requests) == 2
    at.chat_input[0].set_value("And now?").run()
    assert "daily limit of 0.05" in at.error[0].value and len(api.requests) == 2


def test_metrics_without_market_data_show_na_not_zero(app, session_id):
    app.router.sources.clear()
    from trade_performer.domain.enums import SourceFormat
    from trade_performer.domain.policies.validation import RowRules
    from trade_performer.infrastructure.ingestion.tabular import suggest_mapping
    content = (ROOT / "tests" / "fixtures" / "gf01_executions.csv").read_bytes()
    m = suggest_mapping(app.import_trades.read(content, SourceFormat.CSV))
    p = app.import_trades.preview(session_id, "gf.csv", content, SourceFormat.CSV, m.mapping, RowRules(m.profile, "America/New_York"))
    app.import_trades.commit(session_id, p)
    run_id = app.run_analysis.execute(session_id).run_id
    at = open_page("Analysis", run_id=run_id)
    tiles = {x.label: x.value for x in at.metric}
    assert not at.exception and tiles["Arrival slippage"] == tiles["Efficiency score"] == "N/A" and tiles["Net P&L"] == "$111.00"


def test_only_administrators_see_the_list_of_sources(app):
    with app.db.session() as s:
        s.add(t.ResearchDocument(file_hash="a", title="Volume at the close", doc_type="JOURNAL", authors="A. Author", publication="Journal", source_uri="https://example.org",
                                 permission_status="OPEN_LICENSE", status="READY", warnings=[]))
    at = open_page("Knowledge_Base")
    assert not at.exception and at.text_input[0].label == "Search the knowledge base" and not at.dataframe and not at.subheader
    app.settings.app_role = "maintainer"
    at = open_page("Knowledge_Base")
    assert not at.exception and at.subheader[0].value == "Sources (1)" and list(at.dataframe[0].value["Title"]) == ["Volume at the close"]


def test_streamlit_does_not_build_its_own_menu():
    """Streamlit lists every file of a folder called `pages`, which would ignore the switch for Historical Events."""
    assert not (ROOT / "pages").exists() and len(PAGES) == 6


def test_screens_use_the_words_of_the_industry():
    """Every text with a space in it that can reach the screen. Docstrings and the training code, which only scripts use, are left out."""
    academic = re.compile(r"\b(research|papers?|stud(y|ies)|literature|course project)\b", re.IGNORECASE)
    source, found = ROOT / "src" / "trade_performer", []
    for path in [ROOT / "app.py", *(ROOT / "views").glob("*.py"), *(p for p in source.rglob("*.py") if p.name != "search_training.py")]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        notes = {id(x.value) for x in ast.walk(tree) if isinstance(x, ast.Expr)}
        found += [f"{path.name}:{x.lineno}: {x.value}" for x in ast.walk(tree)
                  if isinstance(x, ast.Constant) and isinstance(x.value, str) and " " in x.value and id(x) not in notes and academic.search(x.value)]
    assert not found, found
