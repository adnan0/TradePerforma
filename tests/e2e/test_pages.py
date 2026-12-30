"""Open the real pages with Streamlit's test runner. The database is the test database."""
import ast
import re
import tomllib
from dataclasses import replace
from datetime import datetime, time
from decimal import Decimal
from zlib import crc32

import pytest
from sqlalchemy import delete, select
from streamlit.testing.v1 import AppTest

from trade_performer.application.use_cases.trade_ticket import LIMIT, Leg, Ticket
from trade_performer.domain import fix_tags as tags
from trade_performer.domain.algorithms import ALGORITHMS
from trade_performer.domain.enums import Side
from trade_performer.infrastructure.config import settings as settings_module
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.ingestion.fix_writer import fix_message
from trade_performer.infrastructure.market_data.sources import PACK
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.ui import common
from trade_performer.ui.costs import NAMES, VERDICTS

pytestmark = pytest.mark.db
SAMPLES = ROOT / "tests" / "fixtures" / "samples"       # Fixed examples from January to March 2025, because their results are known
PAGES = {p.stem[3:]: str(p) for p in (ROOT / "views").glob("*.py")}


@pytest.fixture
def folders():
    """Prices and order cost model of the app: a small invented model, so its figures never change."""
    return SAMPLES / "market", ROOT / "tests" / "fixtures" / "order_cost"


@pytest.fixture
def app(db, monkeypatch, tmp_path, folders):
    monkeypatch.setenv("DATABASE_URL", db.engine.url.render_as_string(hide_password=False))
    monkeypatch.setenv("FAISS_INDEX_PATH", str(tmp_path))
    monkeypatch.setenv("MARKET_SAMPLE_DIR", str(folders[0]))
    monkeypatch.setenv("ORDER_COST_PATH", str(folders[1]))
    monkeypatch.setenv("APP_ROLE", "user")
    settings_module.get_settings.cache_clear()
    common.get_app.clear()
    app = common.get_app()
    assert [x.provider for x in app.router.sources] == (["Offline sample"] if folders[0] != NOT_INSTALLED else [])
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


def find(widgets, label):
    return next(x for x in widgets if x.label == label)


def tiles(at):
    return {m.label: m.value for m in at.metric}


def import_csv(content):
    """The steps of a user on the Import page, with a file in New York time that has no errors."""
    at, rows = open_page("Data_Import"), f"{len(content.splitlines()) - 1:,}"
    at.file_uploader[0].upload("demo_executions.csv", content, "text/csv").run()
    assert not at.exception
    next(x for x in at.selectbox if x.label.startswith("Timezone")).select("America/New_York").run()
    next(b for b in at.button if b.label == "Validate file").click().run()
    assert at.metric[0].value == rows and at.metric[1].value == "0"
    next(b for b in at.button if b.label == "Import trades").click().run(timeout=90)
    assert not at.exception and f"Imported {rows} rows" in at.success[0].value
    found = next(x.value for x in at.dataframe if "Finding" in x.value)                             # Every trade is analysed as soon as it is there
    assert re.search(rf"\d+ trades analysed\. {found.groupby(['Symbol', 'Opened']).ngroups} have findings", texts(at)) and found["Details"].str.len().min() > 20


def at_time(hour, minute, second=0):
    return datetime(2025, 3, 7, hour, minute, second)


def ticket(symbol="AAPL", entry="238.10", leave="238.30"):
    """A purchase of 100 shares. Without `leave` the position stays open."""
    closing = Leg(Decimal(leave), at_time(10, 45, 10), order_time=at_time(10, 45, 8), fees=Decimal(1)) if leave else None
    return Ticket(symbol, Side.BUY, Decimal(100), Leg(Decimal(entry), at_time(10, 0, 5), order_time=at_time(10, 0), fees=Decimal(1)), closing, broker="My Broker")


def test_home_creates_a_session(app):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    assert not at.exception
    at.text_input[0].input("My review")
    at.button[0].click().run()
    assert not at.exception and at.sidebar.selectbox[0].options == ["My review"]


def test_a_database_that_does_not_answer_is_explained(app, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://trade_performer:x@127.0.0.1:1/trade_performer")
    settings_module.get_settings.cache_clear()
    common.get_app.clear()
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    assert not at.exception and len(at.error) == 1 and "cannot reach its database" in at.error[0].value and not at.title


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
    assert "There are no trades yet" in texts(open_page("Blotter"))
    assert "turned off" in texts(open_page("Historical_Events"))
    app.flags.set(True, True)
    at = open_page("Historical_Events")
    assert not at.exception and "No event is active yet" in texts(at)


def test_import_analyse_and_ask(app, session_id):
    import_csv((SAMPLES / "demo_executions.csv").read_bytes())
    at = open_page("Analysis")
    next(b for b in at.button if b.label == "Run analysis").click().run()
    assert not at.exception
    tiles = {m.label: m.value for m in at.metric}
    assert tiles["Win rate"].endswith("%") and tiles["Arrival slippage"].endswith("bps") and "N/A" not in tiles.values()
    assert "Demo data" in texts(at) and "Slippage and the normal range" in [x.value for x in at.subheader]
    assert "than the market price just before the order. Orders like these usually cost" in texts(at) and "Expected cost from ten US brokers" in texts(at)
    trades = next(x.value for x in at.dataframe if "Slippage is" in x.value)
    assert set(trades["Slippage is"].dropna()) <= {"Normal", "Above normal", "Better than normal"} and trades["Expected (bps)"].notna().any()
    assert "with random groups" in texts(at) or "at random" in texts(at)                                # The first breakdown is by strategy, and all three have enough trades
    find(at.selectbox, "Break down by").select("Peak and off-peak hours").run()
    assert not at.exception and "A trade belongs to the time of its first entry" in texts(at)
    groups = at.dataframe[0].value.set_index("Group")
    with app.db.session() as s:                         # The table shows the difference for the trades that are compared, not that of two averages over different trades
        stored = {x.group_value: float(x.value) for x in s.scalars(select(t.ExecutionMetric).where(
            t.ExecutionMetric.metric_name == "excess_slippage_bps", t.ExecutionMetric.group_by == "peak_hour"))}
    assert groups["Above expected (bps)"].to_dict() == {common.value_text(k): round(v, 2) for k, v in stored.items()} and len(stored) == 2


PRICES, NOT_INSTALLED = ROOT / "data" / "samples" / "market", ROOT / "tests" / "no-such-folder"


@pytest.mark.parametrize("folders", [
    pytest.param((PRICES, ROOT / "data" / "models" / "order_cost"), id="installed", marks=pytest.mark.skipif(not (PRICES / PACK).is_file(), reason="The offline prices are not installed")),
    pytest.param((NOT_INSTALLED, NOT_INSTALLED), id="new copy")])
def test_the_demo_file_of_the_readme_on_every_page(app, session_id):
    """The first steps of a new user, without internet. Git has neither the prices nor the trained model, and the pages must work without them."""
    import_csv((ROOT / "data" / "samples" / "demo_executions.csv").read_bytes())
    at, has_prices = open_page("Analysis"), bool(app.router.sources)
    next(b for b in at.button if b.label == "Run analysis").click().run(timeout=120)
    unknown = {name for name, value in tiles(at).items() if value == "N/A"}
    assert not at.exception and "Demo data" in texts(at) and unknown == (set() if has_prices else {"Efficiency score", "Arrival slippage", "Entry timing", "Exit timing", "Trend alignment"})
    assert ("the offline prices are not installed" in texts(at)) is not has_prices and ("No market trend for" in texts(at)) <= has_prices
    assert ("Expected cost from ten US brokers" in texts(at)) is (app.order_cost is not None)
    choice = find(at.selectbox, "Break down by")
    assert len(choice.options) == 9
    for name in choice.options:
        find(at.selectbox, "Break down by").select(name).run()
        groups, costs = at.dataframe[0].value, name in ("Strategy", "Broker", "Time of day", "Peak and off-peak hours", "Manual and algorithmic")
        assert not at.exception and ("Slippage (bps)" in groups) is costs, name
        assert list(groups["Group"]) == ["Not available"] if name == "Market trend" and not has_prices else len(groups) >= 2, name
        assert not costs or groups["Slippage (bps)"].notna().any() == has_prices, name
        assert ("Above expected (bps)" in groups) is (costs and app.order_cost is not None), name
        assert ("The chart shows the 6 best and the 6 worst" in texts(at)) is (len(groups) > 12), name
    assert name == "Symbol" and len(groups) >= 60
    at = open_page("Blotter")
    assert not at.exception and at.dataframe[0].value is not None


@pytest.mark.parametrize("folders", [(SAMPLES / "market", ROOT / "tests" / "no-such-folder")])
def test_without_the_trained_model_the_page_says_what_is_missing(app, session_id):
    """The trained model is not in the repository, so this is what a new copy of the project shows."""
    app.tickets.save(session_id, ticket())
    run = app.run_analysis.execute(session_id)
    at = open_page("Analysis", run_id=run.run_id)
    assert app.order_cost is None and not at.exception and "the order cost model was not installed" in texts(at)
    assert not {"Expected (bps)", "Above expected (bps)", "Slippage is"} & {column for x in at.dataframe for column in x.value} and tiles(at)["Efficiency score"] != "N/A"


def test_a_run_from_before_the_expected_cost_says_so(app, session_id):
    app.tickets.save(session_id, ticket())
    run_id = app.run_analysis.execute(session_id).run_id
    with app.db.session() as s:
        s.execute(delete(t.ExecutionMetric).where(t.ExecutionMetric.metric_name.in_(NAMES + ("group_difference_chance",))))
    at = open_page("Analysis", run_id=run_id)
    assert not at.exception and "This run was calculated before the app knew expected costs" in texts(at)


def test_the_panel_compares_slippage_with_the_expected_cost(app, session_id):
    first = app.tickets.save(session_id, ticket())
    at = open_page("Blotter", session_id=session_id, blotter_open=str(first))
    assert not at.exception and "The fills of this trade were" in texts(at) and any(words in texts(at) for _, words, _, _ in VERDICTS.values())
    assert "Calculated from the 20 trading days before the trade" in texts(at) and "which give a usual spread of 1.2 bps" in texts(at)      # Twice the 0.6 of the test model
    waiting = ticket("MSFT", "391.00", "389.00")                                                     # A limit below the market price of about 391.60 has to wait
    at = open_page("Blotter", session_id=session_id, blotter_open=str(app.tickets.save(
        session_id, replace(waiting, entry=replace(waiting.entry, order_type=LIMIT, limit_price=Decimal(391))))))
    assert not at.exception and "The fills of this trade were" not in texts(at) and "waited" in texts(at)


def test_the_assistant_page_shows_its_cost_and_stops_at_the_limit(app, session_id, api, monkeypatch):
    for key, value in {"LLM_PROVIDER": "anthropic", "LLM_MODEL": "claude-opus-5-6", "LLM_API_KEY": "not-a-real-key", "LLM_BASE_URL": api.url, "LLM_DAILY_BUDGET": "0.05"}.items():
        monkeypatch.setenv(key, value)
    settings_module.get_settings.cache_clear()
    common.get_app.clear()
    api.usage, api.plan_stop = {"input_tokens": 5000, "output_tokens": 500}, "max_tokens"          # 0.03 for each request
    at = open_page("Assistant")
    assert not at.exception and r"today: \$0.00 of \$0.05" in at.sidebar.caption[0].value
    assert r"What does a \$10,000 order in NVDA usually cost?" in [b.label for b in at.button]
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


def test_a_trade_is_entered_by_hand_and_analysed(app, session_id):
    at = open_page("Blotter")
    find(at.button, "New trade").click().run()
    find(at.button, "Save trade").click().run()
    assert all(x in at.error[0].value for x in ("Symbol is required", "Quantity is required", "Fill price is required", "Fill time is required"))
    find(at.button_group, "Execution").set_value("Algorithmic").run()
    find(at.selectbox, "Algorithm").select(tags.POV).run()
    find(at.text_input, "Symbol").set_value("aapl")
    find(at.number_input, "Quantity").set_value(100)
    at.number_input(key="entry_price").set_value(238.1)
    at.datetime_input(key="entry_filled").set_value(at_time(10, 0, 5)).run()
    find(at.button, "Save trade").click().run()
    assert "Target % of volume is required" in at.error[0].value and not app.blotter.rows(session_id)
    at.number_input(key="entry_TargetPercent").set_value(10).run()
    find(at.toggle, "The position is already closed").set_value(True).run()
    assert at.selectbox(key="exit_algorithm").value == tags.POV                                     # It starts like the opening order
    at.selectbox(key="exit_algorithm").select(tags.TWAP).run()
    at.time_input(key="exit_StartTime").set_value(time(10, 30))
    at.number_input(key="exit_price").set_value(238.3)
    at.datetime_input(key="exit_filled").set_value(at_time(10, 45, 10)).run()
    opening, closing = ({row.Tag: row.Value for row in x.value.itertuples()} for x in at.dataframe)   # The two fills. Without order times there are no order messages
    assert (opening["55"], opening["847"], opening["849"], "168" in opening) == ("AAPL", "2 (POV)", "0.1 (10% of the market volume)", False)
    assert (closing["55"], closing["847"], closing["168"], "849" in closing) == ("AAPL", "1001 (TWAP)", "20250307-15:30:00.000", False)
    find(at.button, "Save trade").click().run()
    assert not at.exception and not at.error and tiles(at) == {"Gross P&L": "+$20.00", "Holding time": "45 min 5 s"}
    row = app.blotter.rows(session_id)[0]
    assert row.key == at.session_state.blotter_open and row.trade.execution_type.value == "ALGO" and [x.name for x in row.algorithms] == ["POV", "TWAP"]
    assert "Within the market prices from 30 minutes before to 30 minutes after each fill" in texts(at) and "**Slippage**: The source has no order time" in texts(at)


def test_a_new_trade_has_its_findings_in_the_table_and_in_the_panel(app, session_id):
    good, wrong, unknown = (str(app.tickets.save(session_id, x)) for x in (ticket(), ticket("MSFT", "10", "10"), ticket("ZZZZ")))
    at = open_page("Blotter", session_id=session_id, blotter_open=wrong)
    assert not at.exception and "Off-market price" in texts(at) and "MSFT: bought at 10.00 on 2025-03-07 at 10:00, 97." in texts(at)
    shown = at.dataframe[0].value.set_index("Symbol")["Findings"]
    assert shown["MSFT"].startswith("Off-market price") and "Off-market" not in shown["AAPL"] and shown["ZZZZ"] == "Prices missing"
    assert f"3 trades, {sum(x not in ('None', 'Prices missing') for x in shown)} with findings" in texts(at)
    find(at.multiselect, "Findings").select("Off-market price").run()
    assert not at.exception and list(at.dataframe[0].value["Symbol"]) == ["MSFT"]
    at = open_page("Blotter", session_id=session_id, blotter_open=unknown)
    assert "Market prices are missing, so only a part of the rules could be applied." in texts(at) and "The prices are looked up again after " in texts(at)
    at = open_page("Blotter", session_id=session_id, blotter_open=good)
    assert not at.exception and "**Fill prices**" in texts(at) and "Prices are looked up" not in texts(at) and "No rule was triggered" not in texts(at)


def test_a_sell_that_closes_nothing_says_why(app, session_id):
    app.tickets.save(session_id, ticket(leave=None))
    sold = app.tickets.save(session_id, replace(ticket(leave=None), side=Side.SELL, broker="Other Broker", entry=Leg(Decimal("238.30"), at_time(10, 45))))
    at = open_page("Blotter", session_id=session_id, blotter_open=str(sold))
    assert not at.exception and not at.metric and "The open position in AAPL has broker My Broker, and this sell has broker Other Broker." in texts(at)
    assert "delete the ticket below and enter it again" in texts(at)


def test_a_fix_log_is_analysed_after_the_import(app, session_id):
    at = open_page("Data_Import")
    order = ((37, 1), (11, 1), (55, "AAPL"), (54, 1), (38, 10), (60, "20250307-15:00:05"))
    message = fix_message((35, 8), (49, "B"), (56, "C"), (34, 1), (52, "20250307-15:00:05"), (17, 1), (150, "F"), (32, 10), (31, "23.81"), *order)
    at.text_area[0].set_value(message).run()
    find(at.button, "Import log").click().run()
    assert not at.exception and "Stored 1 messages and 1 fills" in at.success[0].value and "1 trade analysed. 1 has findings." in texts(at)
    assert "Off-market price" in set(next(x.value for x in at.dataframe if "Finding" in x.value)["Finding"])


def test_performance_says_when_newer_trades_are_not_part_of_the_run(app, session_id):
    app.tickets.save(session_id, ticket())
    run = app.run_analysis.execute(session_id)
    note = "Trades were added after this analysis"
    assert note not in texts(open_page("Analysis", run_id=run.run_id))
    app.tickets.save(session_id, ticket("MSFT", "391.60", "389.00"))
    assert note in texts(open_page("Analysis", run_id=run.run_id))


def test_each_algorithm_shows_its_own_fields(app, session_id):
    at = open_page("Blotter")
    find(at.button, "New trade").click().run()
    keys = {f"entry_{s.name}" for x in ALGORITHMS.values() for s in x.settings}

    def fields():
        return {x.key: x.label for kind in (at.time_input, at.number_input, at.selectbox, at.text_input) for x in kind if x.key in keys}
    assert fields() == {}
    find(at.button_group, "Execution").set_value("Algorithmic").run()
    for code, algorithm in ALGORITHMS.items():
        find(at.selectbox, "Algorithm").select(code).run()
        assert not at.exception and fields() == {f"entry_{s.name}": s.label for s in algorithm.settings} and algorithm.text in texts(at), algorithm.name
    find(at.selectbox, "Algorithm").select(tags.VWAP).run()
    at.time_input(key="entry_StartTime").set_value(time(10, 0)).run()
    find(at.selectbox, "Algorithm").select(tags.ICEBERG).run()
    assert at.time_input(key="entry_StartTime").value == time(10, 0)                                # Both algorithms have this field
    find(at.button_group, "Execution").set_value("Manual").run()
    assert not at.exception and fields() == {}


def test_the_blotter_names_the_algorithm(app, session_id):
    x = ticket()
    worked = replace(x.entry, algorithm=tags.VWAP, settings={"StartTime": time(10, 0), "MaxPercent": Decimal(10)})
    first = app.tickets.save(session_id, replace(x, entry=worked, exit=replace(x.exit, algorithm=tags.TWAP)))
    app.tickets.save(session_id, ticket("MSFT", "391.60", "389.00"))
    at = open_page("Blotter", session_id=session_id, blotter_open=str(first))
    assert not at.exception and dict(zip(at.dataframe[0].value["Symbol"], at.dataframe[0].value["Execution"])) == {"AAPL": "VWAP, TWAP", "MSFT": "Manual"}
    assert all(x in texts(at) for x in ("Buy order: VWAP", "**2025-03-07 10:00:00**", "Max % of volume **10**", "Sell order: TWAP", "No settings were recorded"))
    assert find(at.multiselect, "Execution").options == ["Algorithmic", "Manual", "TWAP", "VWAP"]
    find(at.multiselect, "Execution").select("Algorithmic").run()
    assert not at.exception and list(at.dataframe[0].value["Symbol"]) == ["AAPL"]


def test_the_same_trade_is_saved_twice_only_after_confirmation(app, session_id):
    app.tickets.save(session_id, ticket(leave=None))
    at = open_page("Blotter")
    find(at.button, "New trade").click().run()
    find(at.text_input, "Symbol").set_value("AAPL")
    find(at.text_input, "Broker (optional)").set_value("My Broker")
    find(at.number_input, "Quantity").set_value(100)
    at.number_input(key="entry_price").set_value(238.1)
    at.datetime_input(key="entry_filled").set_value(at_time(10, 0, 5)).run()
    find(at.button, "Save trade").click().run()
    assert "already has a fill" in at.warning[0].value and find(at.button, "Save trade").disabled and app.blotter.rows(session_id)[0].trade.quantity == 100
    find(at.checkbox, "This is a separate fill. Save it as well.").check().run()
    find(at.button, "Save trade").click().run()
    assert not at.exception and app.blotter.rows(session_id)[0].trade.quantity == 200


def test_an_open_position_is_closed_from_its_panel(app, session_id):
    first = app.tickets.save(session_id, ticket(leave=None))
    at = open_page("Blotter", session_id=session_id, blotter_open=str(first))
    assert not at.exception and tiles(at) == {"Open quantity": "100", "Realised P&L, gross": "$0.00"}
    find(at.button, "Close this position").click().run()
    assert (find(at.text_input, "Symbol").value, find(at.text_input, "Broker (optional)").value, find(at.number_input, "Quantity").value) == ("AAPL", "My Broker", 100)
    assert find(at.button_group, "Side").options == ["Sell"]
    at.number_input(key="entry_price").set_value(238.3)
    at.number_input(key="entry_fees").set_value(1)
    at.datetime_input(key="entry_filled").set_value(at_time(10, 45, 10)).run()
    find(at.button, "Save trade").click().run()
    assert not at.exception and tiles(at) == {"Net P&L": "+$18.00", "Holding time": "45 min 5 s"}


def test_the_panel_closes_and_a_ticket_is_deleted(app, session_id):
    first = app.tickets.save(session_id, ticket())
    at = open_page("Blotter", session_id=session_id, blotter_open=str(first))
    assert not at.exception and tiles(at)["Net P&L"] == "+$18.00" and [x.label for x in at.tabs] == ["Analysis", "Fills", "FIX messages"]
    at.button(key="close_panel").click().run()
    assert not at.exception and not at.metric and len(at.dataframe[0].value) == 1
    at = open_page("Blotter", session_id=session_id, blotter_open=str(first))
    find(at.button, "Yes, delete this ticket").click().run()
    assert not at.exception and "There are no trades yet" in texts(at) and app.blotter.rows(session_id) == []


def test_ticked_trades_are_analysed_together(app, session_id):
    for x in (ticket(), ticket("MSFT", "391.60", "389.00"), ticket("TSLA", "262.80", "263.80")):
        app.tickets.save(session_id, x)
    rows = app.blotter.rows(session_id)
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    assert "3 trade tickets entered by hand" in [x.proto.label for x in at.get("page_link")]
    at.switch_page("views/06_Blotter.py").run()
    assert find(at.button, "Analyse selected").disabled
    wanted = [i for i, r in enumerate(rows) if r.trade.symbol != "TSLA"]
    at.session_state[f"blotter_table_{crc32(''.join(r.key for r in rows).encode())}"] = {"selection": {"rows": wanted, "columns": [], "cells": []}}
    at.run()
    find(at.button, "Analyse 2 selected").click().run()
    assert not at.exception and at.title[0].value == "Performance" and tiles(at)["Net P&L"] == "-$244.00"          # 18 and -262
    assert find(at.multiselect, "Trades from").options == ["Trade tickets (3)"]
    find(at.button, "Run analysis").click().run()
    assert not at.exception and tiles(at)["Net P&L"] == "-$146.00"                                                  # And 98


def test_open_trades_alone_are_not_analysed(app, session_id):
    app.tickets.save(session_id, ticket(leave=None))
    table = f"blotter_table_{crc32(app.blotter.rows(session_id)[0].key.encode())}"
    at = open_page("Blotter", session_id=session_id, **{table: {"selection": {"rows": [0], "columns": [], "cells": []}}})
    assert not at.exception and find(at.button, "Analyse selected").disabled and "1 trade. Tick at least one closed trade" in texts(at)


def test_filters_narrow_the_blotter(app, session_id):
    for x in (ticket(), ticket("MSFT", "391.60", None)):
        app.tickets.save(session_id, x)
    at = open_page("Blotter")
    assert find(at.multiselect, "Symbol").options == ["AAPL", "MSFT"] and find(at.multiselect, "Status").options == ["Closed", "Open"]
    find(at.multiselect, "Status").select("Open").run()
    assert not at.exception and list(at.dataframe[0].value["Symbol"]) == ["MSFT"]
    find(at.multiselect, "Symbol").select("AAPL").run()                                             # The choice of the other filter stays
    assert not at.exception and find(at.multiselect, "Status").value == ["Open"] and "No trades match these filters" in texts(at)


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
    assert not (ROOT / "pages").exists() and len(PAGES) == 7


def test_a_long_text_in_a_table_can_use_a_second_line():
    """Streamlit needs rows above 4 rem for it, and cuts the text without a word when they are lower."""
    theme = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))["theme"]
    assert common.TALL_ROW > 4 * theme["baseFontSize"]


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
