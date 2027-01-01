"""The demo files on both websites: the pages of the first one show what the API sends to the new one. They can go together with the first website."""
import json
from uuid import UUID

import pytest
from conftest_api import make_settings
from streamlit.testing.v1 import AppTest

from trade_performer.bootstrap import build
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.market_data.sources import PACK
from trade_performer.presenters.words import typeset
from trade_performer.ui import common

pytestmark = pytest.mark.db
DEMO = ROOT / "data" / "samples"
ZONE = "America/New_York"
MODEL = ROOT / "data" / "models" / "order_cost"
INSTALLED = (DEMO / "market" / PACK).is_file() and MODEL.is_dir()


@pytest.fixture
def app(request, db, tmp_path):
    """With the small prices of the tests, or with those of the demo and the trained cost model, which Git does not have."""
    folders = {"market_sample_dir": DEMO / "market", "order_cost_path": MODEL} if getattr(request, "param", "") == "demo prices" else {}
    return build(make_settings(db.engine.url.render_as_string(hide_password=False), tmp_path, **folders))


@pytest.fixture
def first_website(app, monkeypatch):
    """Opens a page of the first website with the same app, and so with the same data."""
    monkeypatch.setattr(common, "get_app", lambda: app)

    def page(name, session):
        at = AppTest.from_file(str(ROOT / "views" / name), default_timeout=60)
        at.session_state["session_id"] = UUID(session)
        at.run()
        assert not at.exception
        return at
    return page


def sent(name, folder=DEMO):
    return {"file": (name, (folder / name).read_bytes())}


def press(at, label):
    next(b for b in at.button if b.label == label).click().run()
    assert not at.exception and not at.error
    return at


@pytest.mark.parametrize("name", ["demo_executions.csv", "demo_with_errors.csv", "demo_round_trips.json"])
def test_a_demo_file_gives_the_same_counts_and_the_same_rejected_rows(client, session, first_website, name):
    at = first_website("01_Data_Import.py", session)
    at.file_uploader(key="trade_file").upload(name, (DEMO / name).read_bytes()).run()
    next(x for x in at.selectbox if x.label.startswith("Timezone")).select(ZONE).run()
    press(at, "Validate file")
    old_rows = next((x.value.to_dict("records") for x in at.dataframe if "code" in x.value), [])

    here = f"/api/sessions/{session}/imports"
    read = client.post(f"{here}/read", files=sent(name)).json()
    rules = json.dumps({"profile": read["profile"], "mapping": {f["name"]: f["column"] for f in read["fields"] if f["column"]}, "timeZone": ZONE})
    new = client.post(f"{here}/check", files=sent(name), data={"rules": rules}).json()

    assert [x.value for x in at.metric] == [f"{n:,}" for n in (new["accepted"], new["rejected"], new["duplicates"], len(new["candidates"]))]
    assert old_rows == [{k: x[k] for k in ("row", "field", "value", "reason", "code")} for x in new["rejectedRows"]]
    assert bool(old_rows) == (name == "demo_with_errors.csv")

    # ---- and the same rows are stored
    press(at, "Import trades")
    assert f"Imported {new['accepted']:,} rows. {new['rejected']:,} were rejected and {new['duplicates']:,} were duplicates." in at.success[0].value
    other = client.post("/api/sessions", json={"name": "New website"}).json()["id"]
    done = client.post(f"/api/sessions/{other}/imports", files=sent(name), data={"rules": rules, "choices": json.dumps({"isDemo": True})}).json()
    assert [done[k] for k in ("accepted", "rejected", "duplicates")] == [new[k] for k in ("accepted", "rejected", "duplicates")]
    old, stored = [client.get(f"/api/sessions/{x}/blotter").json() for x in (session, other)]
    assert [without_keys(r) for r in old["rows"]] == [without_keys(r) for r in stored["rows"]] and stored["rows"]


def test_the_demo_log_gives_the_same_messages_and_orders(client, session, first_website):
    name = "demo_orders.fix"
    at = first_website("01_Data_Import.py", session)
    at.file_uploader(key="fix_file").upload(name, (DEMO / name).read_bytes()).run()
    assert not at.exception
    new = client.post(f"/api/sessions/{session}/imports/fix/check", files=sent(name)).json()
    assert {x.label: x.value for x in at.metric} == {"Messages": f"{new['messages']:,}", "Valid": f"{new['valid']:,}", "Repeats": f"{new['repeats']:,}", "Orders": f"{len(new['orders']):,}"}
    orders, messages = (next(x.value.to_dict("records") for x in at.dataframe if column in x.value) for column in ("Average price", "No."))
    assert [(o["Order"], o["Ordered"], o["Filled"], o["Fills"], o["Status"]) for o in orders] == [
        (x["order"], x["ordered"]["value"], x["filled"]["value"], x["fills"], x["status"]) for x in new["orders"]]
    assert [(m["No."], m["Result"]) for m in messages] == [(x["number"], x["result"]) for x in new["lines"]]
    assert [x.value for x in at.warning] == new["warnings"]


def import_the_demo(client, session, folder=DEMO):
    for path, name, more in (("", "demo_executions.csv", True), ("/fix", "demo_orders.fix", False)):
        here, data = f"/api/sessions/{session}/imports{path}", {"choices": json.dumps({"isDemo": True})}
        if more:
            read = client.post(f"{here}/read", files=sent(name, folder)).json()
            data["rules"] = json.dumps({"profile": read["profile"], "mapping": {f["name"]: f["column"] for f in read["fields"] if f["column"]}, "timeZone": ZONE})
        assert client.post(here, files=sent(name, folder), data=data).status_code == 201


def test_the_overview_shows_the_same_figures(client, session, first_website):
    import_the_demo(client, session)
    run = client.post(f"/api/sessions/{session}/runs", json={}).json()["id"]

    at, new = first_website("00_Overview.py", session), client.get(f"/api/sessions/{session}/overview").json()
    assert new["results"]["runId"] == run
    old, figures = {x.label: typeset(x.value) for x in at.metric}, {x["label"]: x["value"]["text"] for x in new["results"]["figures"]}
    assert old[new["results"]["pnlLabel"]].lstrip("+") == new["results"]["total"]["text"].lstrip("+")
    for before, now in (("Win rate", "Win rate"), ("Expectancy per trade", "Average per trade"), ("Max drawdown", "Largest drawdown"), ("Efficiency score", "Efficiency")):
        assert old[before].lstrip("+") == figures[now].lstrip("+"), now
    findings, imports = (next(x.value.to_dict("records") for x in at.dataframe if column in x.value) for column in ("Finding", "File"))
    assert {x["Finding"]: x["Count"] for x in findings} == {x["name"]: x["count"] for x in new["results"]["findings"]}
    assert [(x["File"], x["Status"], x["Accepted"], x["Rejected"], x["Duplicates"]) for x in imports] == [
        (x["file"], x["status"], x["accepted"], x["rejected"], x["duplicates"]) for x in new["imports"]]


@pytest.mark.parametrize("app", ["test prices", pytest.param("demo prices", marks=pytest.mark.skipif(not INSTALLED, reason="The offline prices are not installed"))],
                         indirect=True)
def test_the_performance_page_shows_the_same_figures(client, session, first_website, app):
    """Every figure of the demo session: the tiles, the nine breakdowns, all findings, all trades, and the data behind them."""
    import_the_demo(client, session, app.settings.market_sample_dir.parent)
    run = client.post(f"/api/sessions/{session}/runs", json={"selection": {}}).json()["id"]
    at, new = first_website("02_Analysis.py", session), client.get(f"/api/sessions/{session}/runs/{run}").json()

    old, lines = {x.label: typeset(x.value) for x in at.metric}, {x["label"]: x["value"]["text"].lstrip("+") for x in [*new["results"], *new["quality"], new["arrival"]]}
    for before, now in ((new["pnlLabel"], new["pnlLabel"]), ("Win rate", "Win rate"), ("Expectancy per trade", "Average per trade"), ("Payoff ratio", "Payoff ratio"),
                        ("Max drawdown", "Largest drawdown"), ("Efficiency score", "Efficiency"), ("Entry timing", "Entry timing"), ("Exit timing", "Exit timing"),
                        ("Trend alignment", "With the market trend"), ("Arrival slippage", "Arrival slippage of all trades")):
        assert old.pop(before).lstrip("+") == lines[now], now
    assert not old                                                                          # No tile is left out
    words = " ".join(typeset(x.value) for x in [*at.markdown, *at.caption])
    assert new["slippage"] and all(new["slippage"][k]["text"] in words for k in ("slippage", "expected", "high")) and " ".join(new["slippage"]["notes"]) in words
    assert all(typeset(x) in words for x in [*new["notices"], *new["method"]]) and f"version {new['version']}" in words

    # ---- tables
    def table(column):
        return next(x.value for x in at.dataframe if column in x.value).astype(object)

    def same(before, now, digits):
        return (before is None or before != before) and now is None if before is None or now is None or before != before else before == pytest.approx(now, abs=0.5001 * 10 ** -digits)
    choice = next(x for x in at.selectbox if x.label == "Break down by")
    assert choice.options == [x["name"] for x in new["breakdowns"]] and len(choice.options) == 9
    for shown in new["breakdowns"]:
        next(x for x in at.selectbox if x.label == "Break down by").select(shown["name"]).run()
        assert not at.exception
        groups = {r["Group"]: r for r in table("Group").to_dict("records")}
        assert set(groups) == {g["name"] for g in shown["groups"]}, shown["name"]
        for g in shown["groups"]:
            for column, field in (("Win rate", "winRate"), ("Expectancy", "average"), (new["pnlLabel"], "pnl"), ("Slippage (bps)", "slippage"), ("Above expected (bps)", "excess"),
                                  ("Efficiency", "efficiency")):
                assert same(groups[g["name"]].get(column), g[field]["value"], 2), (shown["name"], g["name"], column)
            assert groups[g["name"]]["Trades"] == g["trades"]
        notes = " ".join(x.value for x in [*at.caption, *at.info])
        assert all(x in notes for x in shown["notes"]) and (shown["chance"] is None or shown["chance"]["text"] in notes), shown["name"]

    findings = table("Finding").to_dict("records")
    assert sorted((x["Type"], x["Level"], x["Strategy"] if isinstance(x["Strategy"], str) else "", typeset(x["Finding"])) for x in findings) == sorted(
        (x["name"], {"review": "Review", "info": "Info"}[x["level"]], x["strategy"] or "", x["text"]) for x in new["findings"]) and findings
    assert any(x.value == f"Not checked, because no limit is set: {new['notChecked']}" for x in at.caption)
    order = [(x["opened"]["at"], x["level"] == "review") for x in new["findings"]]
    assert order == sorted(order, reverse=True), "the latest first, and of the same moment those to review"

    trades = table("Slippage is").to_dict("records")
    assert len(trades) == len(new["trades"]) > 50
    places = [(x["opened"]["at"], x["symbol"]) for x in new["trades"]]
    assert places == sorted(places, reverse=True), "trades of the same moment need an order of their own, or each reload can show another one"
    for before, now in zip(reversed(trades), new["trades"]):
        assert [before[k] if isinstance(before[k], str) else None for k in ("Symbol", "Side", "Trend", "Strategy", "Broker", "Status")] == [now[k] for k in ("symbol", "side", "trend", "strategy", "broker", "status")]
        assert (before["Entry"], before["Exit"]) == (now["opened"]["full"][:16], now["closed"]["full"][:16] if now["closed"] else "")
        assert before["Slippage is"] == now["verdictText"] if now["verdict"] else not isinstance(before["Slippage is"], str)
        for column, field, digits in (("Quantity", "quantity", 4), ("Entry price", "entry", 4), ("Exit price", "exit", 4), (new["pnlLabel"], "pnl", 2), ("Slippage (bps)", "slippage", 1),
                                      ("Expected (bps)", "expected", 1), ("Efficiency", "efficiency", 1)):
            assert same(before[column], (now[field] or {}).get("value"), digits), (now["symbol"], column)

    prices = table("Interval").to_dict("records")
    assert [[x[k] for k in ("Symbol", "From", "To", "Provider", "Adjustment", "Dataset", "Coverage", "Notes")] for x in prices] == [
        [x[k] for k in ("symbol", "start", "end", "provider", "adjustment", "dataset", "coverage", "notes")] for x in new["series"]] and prices


def without_keys(row):
    return {k: v for k, v in row.items() if k != "key"}
