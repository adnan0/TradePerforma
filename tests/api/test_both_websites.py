"""The demo files on both websites: the pages of the first one show what the API sends to the new one. They can go together with the first website."""
import json
from uuid import UUID

import pytest
from streamlit.testing.v1 import AppTest

from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.presenters.words import typeset
from trade_performer.ui import common

pytestmark = pytest.mark.db
DEMO = ROOT / "data" / "samples"
ZONE = "America/New_York"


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


def sent(name):
    return {"file": (name, (DEMO / name).read_bytes())}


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


def test_the_overview_shows_the_same_figures(client, session, first_website):
    for path, name, more in (("", "demo_executions.csv", True), ("/fix", "demo_orders.fix", False)):
        here, data = f"/api/sessions/{session}/imports{path}", {"choices": json.dumps({"isDemo": True})}
        if more:
            read = client.post(f"{here}/read", files=sent(name)).json()
            data["rules"] = json.dumps({"profile": read["profile"], "mapping": {f["name"]: f["column"] for f in read["fields"] if f["column"]}, "timeZone": ZONE})
        assert client.post(here, files=sent(name), data=data).status_code == 201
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


def without_keys(row):
    return {k: v for k, v in row.items() if k != "key"}
