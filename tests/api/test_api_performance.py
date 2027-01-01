"""One analysis through the API: every figure is the stored one, and a new analysis has exactly the trades that were chosen."""
from collections import Counter
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete
from test_api_overview import bring
from test_api_trades import CLOSED, order, ticket

from trade_performer.infrastructure.persistence import tables as t
from trade_performer.presenters import costs, results
from trade_performer.presenters.words import format_value, typeset, usd, value_text

pytestmark = pytest.mark.db


@pytest.fixture
def demo(client, session):
    for name in ("demo_executions.csv", "demo_orders.fix"):
        bring(client, session, name, isDemo=True)
    return session


def start(client, session, status=201, **selection):
    answer = client.post(f"/api/sessions/{session}/runs", json={"selection": selection})
    assert answer.status_code == status, answer.text
    return answer.json()["id"] if status == 201 else answer.json()


def opened(client, session, run):
    answer = client.get(f"/api/sessions/{session}/runs/{run}")
    assert answer.status_code == 200, answer.text
    return answer.json()


def matching(client, session, **selection):
    return client.post(f"/api/sessions/{session}/runs/check", json=selection).json()


def enter(client, session, **more):
    saved = client.post(f"/api/sessions/{session}/tickets", json={"ticket": ticket(**more)})
    assert saved.status_code == 201, saved.text
    return saved.json()


def test_the_figures_are_those_of_the_analysis(client, app, demo):
    run = start(client, demo, startingEquity="100000", lossLimit="250")
    view, seen = app.runs.view(UUID(demo), UUID(run)), opened(client, demo, run)
    whole, closed = view.whole, view.closed
    assert seen["facts"] == [f"{len(closed)} closed trades", results.period_text(x.exit_trade_date for x in closed), "Gross, some fees are unknown", "New York time"] and seen["isDemo"]
    names = ("total_pnl", "win_rate", "expectancy_per_trade", "payoff_ratio", "max_drawdown", "efficiency_score", "slippage_score", "entry_timing_score", "exit_timing_score", "regime_alignment_rate",
             "arrival_slippage_bps")
    lines = [*seen["results"], *seen["quality"], seen["arrival"]]
    assert len(lines) == len(names)
    for name, line in zip(names, lines):
        m = whole[name]
        assert line["value"]["text"].lstrip("+") == typeset(format_value(m)) and line["value"]["value"] == pytest.approx(float(m.value), abs=1e-6), name
        assert f"{m.sample_size} trade" in line["meaning"], name
    assert seen["results"][-1]["note"] == f"{whole['max_drawdown_pct'].value:.1f}% of the equity at the peak before it"

    # ---- slippage against the normal range
    c, shown = costs.cost_check(whole), seen["slippage"]
    assert [shown[k]["value"] for k in ("slippage", "expected", "low", "high")] == [pytest.approx(x, abs=1e-4) for x in (c.slippage, c.expected, c.low, c.high)]
    assert shown["label"] == costs.VERDICT_TEXT[c.verdict][1] and shown["notes"] == [f"Covers {c.trades} of {len(closed)} closed trades.", typeset(costs.basis_text(c))] and seen["slippageNote"] == ""
    assert seen["method"] == costs.method(c.basis)


def test_the_two_curves_have_one_value_for_each_closed_trade(client, app, demo):
    run = start(client, demo)
    view, seen = app.runs.view(UUID(demo), UUID(run)), opened(client, demo, run)
    data, cents = view.series(), 0.005 * len(view.closed)           # Results are stored in full cents
    for name, place in (("curve", 1), ("drawdown", 2)):
        assert seen[name]["totals"] == [pytest.approx(float(x[place]), abs=cents) for x in data] and seen[name]["days"][-1]["trades"] == len(data) > 20, name
    lowest, worst = seen["drawdown"]["mark"], view.metric("max_drawdown").value
    assert min(seen["drawdown"]["totals"]) == seen["drawdown"]["totals"][lowest["trade"] - 1] == -float(worst)
    assert lowest["text"].startswith(typeset(usd(-worst))) and lowest["text"] in seen["drawdown"]["words"]


def test_every_breakdown_has_the_stored_groups(client, app, demo):
    run = start(client, demo)
    view, seen = app.runs.view(UUID(demo), UUID(run)), opened(client, demo, run)
    assert [x["name"] for x in seen["breakdowns"]] == list(results.BREAKDOWNS.values()) and len(seen["breakdowns"]) == 9
    compared = 0
    for shown in seen["breakdowns"]:
        stored = {value_text(g): m for g, m in view.groups(shown["code"]).items() if g and m["trade_count"].sample_size}
        assert {g["name"] for g in shown["groups"]} == set(stored) and shown["groups"], shown["code"]
        left_out = len(view.closed) - sum(g["trades"] for g in shown["groups"])
        assert any(n.startswith(f"{left_out} closed trade") for n in shown["notes"]) is (left_out > 0) and (left_out > 0) == (shown["code"] in ("strategy", "strategy_regime"))
        for g in shown["groups"]:
            m = stored[g["name"]]
            for field, name in (("winRate", "win_rate"), ("average", "expectancy_per_trade"), ("pnl", "total_pnl"), ("slippage", "arrival_slippage_bps"), ("excess", "excess_slippage_bps"),
                                ("efficiency", "efficiency_score")):
                known = name in m and m[name].value is not None
                assert g[field]["value"] == (pytest.approx(float(m[name].value), abs=1e-4) if known else None), (shown["code"], g["name"], name)
            c = costs.cost_check(m)
            compared += c is not None
            assert (g["cost"] is None) if c is None else (g["cost"]["label"] == costs.VERDICT_TEXT[c.verdict][0])
        small = [g["name"] for g in shown["groups"] if g["trades"] < 10]
        assert any("not comparable" in n for n in shown["notes"]) is bool(small)
        pnl = [g["pnl"]["value"] for g in shown["groups"]]
        assert shown["code"] == "session" or pnl == sorted(pnl, reverse=True)
    assert compared > 5 and [g["name"] for g in seen["breakdowns"][2]["groups"]] == [x for x in ("Pre-market", "Opening", "Midday", "Closing", "After hours") if x in {
        g["name"] for g in seen["breakdowns"][2]["groups"]}]
    chance = view.groups("strategy")[None]["group_difference_chance"].value
    assert seen["breakdowns"][0]["chance"]["mayBeChance"] is (chance >= results.CHANCE_LIMIT)


def test_findings_and_trades_are_complete_and_lead_to_the_blotter(client, app, demo):
    run = start(client, demo, lossLimit="100")
    view, seen = app.runs.view(UUID(demo), UUID(run)), opened(client, demo, run)
    rows = {r["key"]: r for r in client.get(f"/api/sessions/{demo}/blotter").json()["rows"]}
    assert Counter((f["name"], f["text"]) for f in seen["findings"]) == Counter((value_text(f.finding_type), typeset(f.message)) for f in view.findings)
    assert seen["notChecked"] == "limit for the value of a position, allowed trading hours" and any(f["name"] == "Rule violation" for f in seen["findings"])
    assert [f["opened"]["at"] for f in seen["findings"]] == sorted((f["opened"]["at"] for f in seen["findings"]), reverse=True)
    for f in seen["findings"]:
        assert rows[f["key"]]["symbol"] == f["trade"] if f["key"] else f["trade"].endswith("trades"), f
    assert sum(f["key"] is not None for f in seen["findings"]) == sum(f.trade_id is not None for f in view.findings)

    assert len(seen["trades"]) == len(view.trades) and {x["key"] for x in seen["trades"]} == {k for k, r in rows.items() if r["status"] != "Unmatched"}
    for x, stored in zip(seen["trades"], reversed(view.trades)):
        row, m = rows[x["key"]], view.trade_metrics.get(stored.trade_id, {})
        assert (x["symbol"], x["side"], x["status"], x["strategy"], x["broker"], x["opened"]["at"]) == (
            row["symbol"], row["side"], row["status"], row["strategy"], row["broker"], row["opened"]["at"])
        assert (x["pnl"] or {}).get("value") == (None if stored.gross_pnl is None else float(stored.gross_pnl))
        assert x["slippage"]["value"] == (pytest.approx(float(m["arrival_slippage_bps"].value), abs=1e-4) if "arrival_slippage_bps" in m and m["arrival_slippage_bps"].value is not None else None)
        verdict = costs.verdict(m.get("excess_slippage_bps"))
        assert x["verdictText"] == (costs.VERDICT_TEXT[verdict][0] if verdict else "Not available")


def test_the_data_behind_the_analysis_is_listed(client, app, demo):
    run = start(client, demo)
    view, seen = app.runs.view(UUID(demo), UUID(run)), opened(client, demo, run)
    series = results.price_series(view, "America/New_York")
    assert [(x["symbol"], x["start"], x["end"], x["provider"]) for x in seen["series"]] == [(x.symbol, x.start, x.end, x.provider) for x in series] and series
    assert {x["prices"] for x in seen["prices"]} == {"Daily prices", "One-minute prices"} and len(seen["prices"]) < len(seen["series"])
    assert len(seen["notices"]) == len(view.run.warnings) > 0 and not any("_" in x for x in seen["notices"]) and seen["version"] == view.run.formula_version
    settings = {x["code"]: x["name"] for x in seen["settings"]}
    assert settings["Sample, min group"] == "10" and settings["Rules, max loss per trade"] == "Not set" and len(settings) == len(seen["settings"])


def test_a_new_analysis_has_only_the_chosen_trades(client, app, demo):
    enter(client, demo, exit=CLOSED["exit"])
    enter(client, demo, symbol="MSFT", entry=order("390.10", "11:00:05"), plannedStop=None, plannedTarget=None, reference="TP0123456789AC")          # Still open
    offer = client.get(f"/api/sessions/{demo}/runs/choices").json()
    fills = app.blotter.fills(UUID(demo))
    assert [x["file"] for x in offer["files"]] == ["demo_orders.fix", "demo_executions.csv"] and offer["tickets"] == 2
    assert offer["symbols"] == sorted({e.symbol for e in fills}) and offer["brokers"] == sorted({e.broker for e in fills if e.broker}) and "ORB-1" in offer["strategies"]
    assert (offer["firstDay"], offer["lastDay"]) == (str(min(e.trade_date for e in fills)), str(max(e.trade_date for e in fills)))

    everything = matching(client, demo)
    assert everything["trades"] == sum(r["status"] != "Unmatched" for r in client.get(f"/api/sessions/{demo}/blotter").json()["rows"]) > everything["closed"]
    only = offer["files"][0]["id"]
    for chosen in ({"files": [only], "tickets": False}, {"files": [], "tickets": True}, {"symbols": offer["symbols"][:2]}, {"strategies": ["ORB-1"]}, {"brokers": offer["brokers"][:1]},
                   {"start": offer["firstDay"], "end": offer["firstDay"]}, {"symbols": offer["symbols"][:3], "strategies": ["ORB-1"], "tickets": False}):
        found = matching(client, demo, **chosen)
        assert 0 < found["trades"] < everything["trades"], chosen
        seen = opened(client, demo, start(client, demo, **chosen))
        assert len(seen["trades"]) == found["trades"] and sum(x["status"] == "Closed" for x in seen["trades"]) == found["closed"], chosen
        assert all(x["symbol"] in chosen.get("symbols", offer["symbols"]) and x["strategy"] in chosen.get("strategies", [x["strategy"]])
                   and x["broker"] in chosen.get("brokers", [x["broker"]]) for x in seen["trades"]), chosen
    assert len(client.get(f"/api/sessions/{demo}/runs").json()) == 7


def test_a_selection_that_cannot_be_used_is_explained(client, demo):
    enter(client, demo)                                             # Still open
    assert matching(client, demo, files=[]) == {"trades": 1, "closed": 0, "text": "1 trade matches, but it is still open"}
    for chosen in ({"files": []}, {"symbols": ["NOSUCH"]}):
        assert start(client, demo, 422, **chosen)["message"] == "No closed trade matches this selection, and open trades have no result yet."
    gone = start(client, demo, 404, files=[str(uuid4())])
    assert gone["message"] == "1 of the chosen files is not in this session any more."
    for wrong in ({"startingEquity": "-5"}, {"lossLimit": "abc"}, {"start": "yesterday"}):
        assert start(client, demo, 422, **wrong)["code"] == "INVALID_REQUEST"
    key = client.get(f"/api/sessions/{demo}/blotter").json()["rows"][0]["key"]
    assert client.post(f"/api/sessions/{demo}/runs", json={"trades": [key], "selection": {}}).status_code == 422
    assert client.get(f"/api/sessions/{demo}/runs").json() == []


def test_an_analysis_belongs_to_its_session(client, demo):
    run, other = start(client, demo), client.post("/api/sessions", json={"name": "Other"}).json()["id"]
    for here, wanted in ((other, run), (demo, uuid4())):
        answer = client.get(f"/api/sessions/{here}/runs/{wanted}")
        assert answer.status_code == 404, answer.text
    assert client.get(f"/api/sessions/{uuid4()}/runs/choices").status_code == 404


def test_trades_that_came_later_are_reported(client, session):
    enter(client, session, exit=CLOSED["exit"])
    run = start(client, session)
    seen = opened(client, session, run)
    assert not seen["isOutdated"] and not seen["isDemo"] and seen["fewTrades"].startswith("There are few trades")
    enter(client, session, symbol="MSFT", entry=order("390.10", "11:00:05"), exit=order("391", "11:30:00"), plannedStop=None, plannedTarget=None, reference="TP0123456789AC")
    assert opened(client, session, run)["isOutdated"] and not opened(client, session, start(client, session))["isOutdated"]


def test_only_open_trades_have_no_results(client, app, session):
    enter(client, session)
    run = app.run_analysis.execute(UUID(session)).run_id
    seen = opened(client, session, run)
    assert [x["status"] for x in seen["trades"]] == ["Open"] and seen["trades"][0]["pnl"] is None
    assert not any(seen[k] for k in ("facts", "results", "quality", "curve", "drawdown", "slippage")) and all(not x["groups"] for x in seen["breakdowns"])


def test_an_old_analysis_says_why_there_is_no_comparison(client, app, session):
    enter(client, session, exit=CLOSED["exit"])
    run = start(client, session)
    with app.db.session() as s:
        s.execute(delete(t.ExecutionMetric).where(t.ExecutionMetric.metric_name.in_((*costs.NAMES, "group_difference_chance"))))
    seen = opened(client, session, run)
    assert seen["slippage"] is None and seen["slippageNote"].startswith("This run was calculated before the app knew expected costs") and seen["method"] == []
    assert seen["trades"][0]["verdict"] is None and all(x["chance"] is None for x in seen["breakdowns"])
