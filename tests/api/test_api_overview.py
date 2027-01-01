"""The overview of a session and the findings after an import: the same figures, counts, and rows as on the pages of the first website."""
import json
from collections import Counter
from uuid import UUID

import pytest
from conftest_api import SAMPLES
from test_api_imports import rules, sent
from test_api_trades import CLOSED, ticket

from trade_performer.presenters.words import format_value, typeset, usd, value_text

pytestmark = pytest.mark.db


def bring(client, session, name, **choices):
    here = f"/api/sessions/{session}/imports"
    if name.endswith(".fix"):
        return client.post(f"{here}/fix", files=sent(name), data={"choices": json.dumps(choices)}).json()
    read = client.post(f"{here}/read", files=sent(name)).json()
    return client.post(here, files=sent(name), data={"rules": rules(read), "choices": json.dumps(choices)}).json()


def overview(client, session, **query):
    answer = client.get(f"/api/sessions/{session}/overview", params=query)
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_what_comes_next_until_there_are_results(client, session):
    assert overview(client, session) == {"results": None, "nextStep": "import", "imports": [], "tickets": 0, "runs": []}
    assert client.post(f"/api/sessions/{session}/runs", json={}).json()["message"] == "There is no closed trade yet, and open trades have no result."
    bring(client, session, "demo_with_errors.csv")
    seen = overview(client, session)
    assert seen["nextStep"] == "analysis" and [x["file"] for x in seen["imports"]] == ["demo_with_errors.csv"]


def test_the_overview_shows_the_figures_of_the_analysis(client, app, session):
    for name in ("demo_executions.csv", "demo_orders.fix"):
        bring(client, session, name, isDemo=True)
    run = client.post(f"/api/sessions/{session}/runs", json={}).json()["id"]
    assert len(client.get(f"/api/sessions/{session}/runs").json()) == 1

    view, seen = app.runs.view(UUID(session), UUID(run)), overview(client, session)
    shown, closed = seen["results"], [x for x in view.trades if x.status == "CLOSED"]
    assert (shown["runId"], shown["isDemo"], shown["isOutdated"], seen["nextStep"]) == (run, True, False, None)
    assert shown["pnlLabel"] == ("Net P&L" if view.basis == "NET" else "Gross P&L") and shown["total"]["value"] == float(view.metric("total_pnl").value)
    figures = {x["label"]: x for x in shown["figures"]}
    for label, name in (("Win rate", "win_rate"), ("Largest drawdown", "max_drawdown"), ("Slippage", "arrival_slippage_bps"), ("Efficiency", "efficiency_score")):
        assert figures[label]["value"] == {"value": float(view.metric(name).value), "text": typeset(format_value(view.metric(name)))}, label
    assert figures["Average per trade"]["value"]["value"] == float(view.metric("expectancy_per_trade").value) and figures["Average per trade"]["signed"]
    assert figures["Win rate"]["note"] == f"{view.metric('win_count').value:.0f} of {len(closed)} trades"

    # ---- the chart: one value for each closed trade, as in the chart of the first website
    data, curve = view.series(), shown["curve"]
    assert curve["totals"][:-1] == [float(total) for _, total, _ in data][:-1] and len(data) == len(closed) > 20
    assert curve["totals"][-1] == shown["total"]["value"] and abs(curve["totals"][-1] - float(data[-1][1])) < 0.005 * len(data)      # Results are stored in full cents
    assert usd(shown["total"]["value"]) in curve["words"]
    assert curve["days"][-1]["trades"] == len(data) and sorted(x["trades"] for x in curve["days"]) == [x["trades"] for x in curve["days"]]
    assert [x["day"] for x in curve["days"]] == sorted({str(x.exit_trade_date) for x in closed})
    top = max(total for _, total, _ in data)
    assert curve["highest"] is None if top <= 0 else float(top) == curve["totals"][curve["highest"]["trade"] - 1] and curve["highest"]["text"].startswith(usd(top))

    # ---- findings by type, and strategies
    assert {x["name"]: x["count"] for x in shown["findings"]} == {value_text(k): n for k, n in Counter(f.finding_type for f in view.findings).items()}
    assert [x["count"] for x in shown["findings"]] == sorted((x["count"] for x in shown["findings"]), reverse=True)
    groups = {k: m for k, m in view.groups("strategy").items() if k and m["trade_count"].sample_size}
    assert {x["name"]: x["pnl"]["value"] for x in shown["strategies"]} == {k: float(m["total_pnl"].value) for k, m in groups.items()}
    assert [x["pnl"]["value"] for x in shown["strategies"]] == sorted((x["pnl"]["value"] for x in shown["strategies"]), reverse=True)


def test_findings_that_lead_to_the_blotter_are_found_there(client, session):
    bring(client, session, "demo_executions.csv")
    client.post(f"/api/sessions/{session}/runs", json={})
    shown, rows = overview(client, session)["results"], client.get(f"/api/sessions/{session}/blotter").json()["rows"]
    for x in shown["findings"]:
        assert any(f["name"] == x["name"] for r in rows for f in r["findings"]) or not x["inBlotter"], x
    flagged = sum(bool(r["findings"]) for r in rows if r["status"] != "Unmatched")
    assert shown["review"] == f"**{flagged} of {sum(r['status'] != 'Unmatched' for r in rows)}** trades have findings."


def test_imports_tickets_and_analyses_are_listed(client, app, session):
    for name in ("demo_with_errors.csv", "demo_round_trips.json", "demo_orders.fix"):
        bring(client, session, name, isDemo=name.endswith("fix"))
    client.post(f"/api/sessions/{session}/tickets", json={"ticket": CLOSED})
    seen, stored = overview(client, session), app.blotter.imports(UUID(session))
    assert seen["tickets"] == 1 and [x["file"] for x in seen["imports"]] == ["demo_orders.fix", "demo_round_trips.json", "demo_with_errors.csv"]
    assert [(x["id"], x["accepted"], x["rejected"], x["duplicates"], x["isDemo"], x["format"]) for x in seen["imports"]] == [
        (str(i.import_id), i.accepted_count, i.rejected_count, i.duplicate_count, i.is_synthetic, i.source_format) for i in stored if i.profile != "TICKET"]
    assert {x["status"] for x in seen["imports"]} == {"Imported"}

    runs = [client.post(f"/api/sessions/{session}/runs", json={}).json()["id"] for _ in range(11)]
    seen = overview(client, session)
    assert [x["id"] for x in seen["runs"]] == runs[:0:-1] and {(x["type"], x["status"], x["isAnalysis"]) for x in seen["runs"]} == {("Trade analysis", "Completed", True)}
    assert [x["notices"] for x in seen["runs"]] == [len(r.warnings) for r in app.runs.list(UUID(session))[:10]]
    assert seen["results"]["runId"] == runs[-1] and overview(client, session, run=runs[0])["results"]["runId"] == runs[0]
    assert overview(client, session, run=UUID(int=0))["results"]["runId"] == runs[-1]                   # An address can name an analysis of another session


def test_trades_that_came_after_the_analysis_are_mentioned(client, session):
    bring(client, session, "demo_round_trips.json")
    client.post(f"/api/sessions/{session}/runs", json={})
    assert not overview(client, session)["results"]["isOutdated"]
    client.post(f"/api/sessions/{session}/tickets", json={"ticket": ticket()})
    assert overview(client, session)["results"]["isOutdated"]
    client.post(f"/api/sessions/{session}/runs", json={})
    assert not overview(client, session)["results"]["isOutdated"]


@pytest.mark.parametrize("name", ["demo_executions.csv", "demo_orders.fix", "demo_round_trips.json"])
def test_the_findings_of_the_new_trades(client, app, session, name):
    client.post(f"/api/sessions/{session}/tickets", json={"ticket": CLOSED})
    done = bring(client, session, name)
    seen, rows = client.get(f"/api/sessions/{session}/imports/{done['id']}/findings").json(), app.blotter.rows(UUID(session))
    checks = app.run_analysis.check(UUID(session), [r.trade for r in rows if r.trade], [r.fills[0] for r in rows if r.trade is None])
    new = [r for r in rows if any(str(i.import_id) == done["id"] for i in r.imports)]
    assert [(x["key"], x["text"]) for x in seen["findings"]] == [(r.key, typeset(f.message)) for r in new for f in checks[r.key].findings]
    assert seen["summary"].startswith(f"{len(new)} trades analysed. ") and seen["problem"] is None
    missing = sum(not checks[r.key].has_prices for r in new)
    assert (f" {missing} trade" in seen["missingPrices"]) if missing else seen["missingPrices"] == ""
    nothing = client.get(f"/api/sessions/{session}/imports/{UUID(int=0)}/findings").json()
    assert (nothing["summary"], nothing["findings"]) == ("", [])


def test_the_demo_file_with_errors_has_the_known_result(client, session):
    """Its rows are described in SOURCES.md: two good ones, four wrong ones, and one that is there twice."""
    here, name = f"/api/sessions/{session}/imports", "demo_with_errors.csv"
    read = client.post(f"{here}/read", files=sent(name)).json()
    check = client.post(f"{here}/check", files=sent(name), data={"rules": rules(read)}).json()
    lines = (SAMPLES / name).read_text(encoding="utf-8").splitlines()
    assert check["accepted"] + check["rejected"] + check["duplicates"] + len(check["candidates"]) == len(lines) - 1 == read["rows"]
    assert check["rejected"] == len({x["row"] for x in check["rejectedRows"]}) > 0
