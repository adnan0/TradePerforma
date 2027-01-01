"""Every answer about trades is compared with the result of the use cases that the other website calls."""
from datetime import UTC, datetime
from decimal import Decimal as D
from uuid import UUID

import pytest
from conftest_api import SAMPLES
from parts import load_run

from trade_performer.application.use_cases.run_analysis import AnalysisFilter
from trade_performer.domain.algorithms import ALGORITHMS
from trade_performer.domain.enums import PnlBasis, SourceFormat, TradeStatus
from trade_performer.domain.policies.validation import RowRules
from trade_performer.domain.services.metrics import choose_basis
from trade_performer.presenters.trades import in_short, worked_by
from trade_performer.presenters.words import format_value, short_time, typeset

pytestmark = pytest.mark.db
REFERENCE = "TP0123456789AB"


def order(price, filled, **more):
    return {"price": price, "filledAt": f"2025-03-07T{filled}", "fees": "1", **more}


def ticket(**more):
    return {"symbol": "aapl", "side": "BUY", "quantity": "100", "broker": "My Broker", "strategy": "ORB-1", "plannedStop": "237", "plannedTarget": "240", "reference": REFERENCE,
            "entry": order("238.10", "10:00:05", orderTime="2025-03-07T10:00:00", orderType="2", limitPrice="238.20"), **more}


CLOSED = ticket(exit=order("238.30", "10:45:10", orderTime="2025-03-07T10:45:08"))


@pytest.fixture
def demo(app, session):
    """The demo trades of the first website: a file and a FIX log."""
    content = (SAMPLES / "demo_executions.csv").read_bytes()
    table = app.import_trades.read(content, SourceFormat.CSV)
    found = app.import_trades.suggest(table)
    app.import_trades.commit(session, app.import_trades.preview(session, "demo_executions.csv", content, SourceFormat.CSV, found.mapping, RowRules(found.profile, "America/New_York")),
                             is_synthetic=True)
    app.import_fix.execute(session, "demo_orders.fix", (SAMPLES / "demo_orders.fix").read_bytes())
    return UUID(session)


def test_what_a_page_has_to_know_first(client, app):
    info = client.get("/api/app").json()
    assert (info["role"], info["timeZone"], info["uploadMaxMb"], info["historicalEvents"]) == ("user", "America/New_York", 25, False)
    assert [(a["code"], a["name"], [s["name"] for s in a["settings"]]) for a in info["algorithms"]] == [(a.code, a.name, [s.name for s in a.settings]) for a in ALGORITHMS.values()]
    assert [x["name"] for x in info["sides"]] == ["Buy", "Sell", "Sell short"] and [x["name"] for x in info["orderTypes"]] == ["Market", "Limit", "Stop", "Stop limit"]


def test_sessions_are_listed_created_and_deleted(client, app):
    assert client.get("/api/sessions").json() == []
    first = client.post("/api/sessions", json={"name": "  Q1   review "}).json()
    second = client.post("/api/sessions", json={"name": "Practice", "isPractice": True}).json()
    assert [(x["id"], x["name"], x["isPractice"]) for x in client.get("/api/sessions").json()] == [(second["id"], "Practice", True), (first["id"], "Q1 review", False)]
    assert client.delete(f"/api/sessions/{first['id']}").status_code == 204
    assert [x["id"] for x in client.get("/api/sessions").json()] == [second["id"]]
    for answer in (client.delete(f"/api/sessions/{first['id']}"), client.get(f"/api/sessions/{first['id']}/blotter")):
        assert answer.status_code == 404 and answer.json()["code"] == "WRONG_SESSION"
    assert client.post("/api/sessions", json={"name": "   "}).json()["message"] == "Give the session a name."
    assert client.post("/api/sessions", json={"name": "x" * 121}).status_code == 422


def test_the_blotter_shows_what_the_use_cases_say(client, app, demo):
    rows = app.blotter.rows(demo)
    checks = app.run_analysis.check(demo, [r.trade for r in rows if r.trade], [r.fills[0] for r in rows if r.trade is None])
    net, answer = choose_basis([r.trade for r in rows if r.trade]) is PnlBasis.NET, client.get(f"/api/sessions/{demo}/blotter").json()
    assert len(answer["rows"]) == len(rows) > 50 and answer["pnlLabel"] == ("Net P&L" if net else "Gross P&L") and answer["hasDemo"] and answer["problem"] is None
    for r, shown in zip(rows, answer["rows"]):
        x, first = r.trade, r.fills[0].execution
        assert (shown["key"], shown["symbol"], shown["broker"], shown["strategy"], shown["execution"], shown["sources"]) == (
            r.key, first.symbol, first.broker, first.strategy_id, worked_by(r), list(r.sources))
        assert [f["name"] for f in shown["findings"]] == [n for n in in_short(checks[r.key]) if n not in ("None", "Prices missing")]
        assert shown["check"] == ("checked" if checks[r.key].has_prices else "prices-missing")
        if x is None:
            assert (shown["status"], shown["side"], shown["opened"], shown["pnl"]) == ("Unmatched", "Sell", None, None)
            continue
        pnl = x.net_pnl if net else x.gross_pnl
        assert shown["entry"]["value"] == float(x.avg_entry) and datetime.fromisoformat(shown["opened"]["at"]) == x.entry_at
        assert (shown["pnl"] and shown["pnl"]["value"]) == (None if pnl is None else float(pnl))
        if pnl:
            assert shown["pnl"]["text"] == f"{'+' if pnl > 0 else '−'}${abs(pnl):,.2f}"


def test_one_trade_shows_the_figures_of_the_use_case(client, app, demo):
    """For every trade of the demo data, so that no combination of missing prices, open positions, and algorithms fails."""
    rows, seen = app.blotter.rows(demo), set()
    for r in rows:
        shown = client.get(f"/api/sessions/{demo}/trades/{r.key}").json()
        assert shown["row"]["key"] == r.key and len(shown["fills"]) == len(r.fills)
        seen.add((shown["row"]["status"], shown["analysis"] is not None and shown["analysis"]["slippage"] is not None, bool(shown["analysis"] and shown["analysis"]["charts"])))
        if r.trade is None:
            assert shown["analysis"] is None and "**New trade**" in shown["advice"]
            continue
        figures = app.run_analysis.one_trade(r.trade).metrics
        lines = {x["label"]: x["value"] for x in shown["analysis"]["scores"] + shown["analysis"]["measures"]}
        for label, name in (("Efficiency score", "efficiency_score"), ("Arrival slippage", "arrival_slippage_bps"), ("Price improvement", "price_improvement_bps"),
                            ("Entry timing", "entry_timing_score"), ("Exit timing", "exit_timing_score"), ("Planned risk/reward", "planned_risk_reward")):
            m = figures[name]
            assert lines[label] == {"value": None if m.value is None else float(m.value), "text": typeset(format_value(m))}, (r.key, label)
        assert (shown["closing"] is not None) == (r.trade.status is TradeStatus.OPEN)
    assert ("Closed", True, True) in seen


def test_the_original_data_is_the_same(client, app, demo):
    for r in app.blotter.rows(demo)[:40]:
        expected, shown = app.blotter.records(demo, r), client.get(f"/api/sessions/{demo}/trades/{r.key}/records").json()
        assert [(x.title, [f["Value"] for f in x.fields]) for x in expected] == [(x["title"], [f["value"] for f in x["fields"]]) for x in shown]


def test_chosen_trades_become_one_analysis(client, app, demo):
    rows = app.blotter.rows(demo)
    closed, still_open = [r.key for r in rows if r.status == "CLOSED"][:2], [r.key for r in rows if r.status == "OPEN"][:1]
    made = client.post(f"/api/sessions/{demo}/runs", json={"trades": closed}).json()["id"]
    other = app.run_analysis.execute(demo, filters=AnalysisFilter(trades=tuple(closed)))
    a, b = load_run(app.db, demo, made), load_run(app.db, demo, other.run_id)
    assert a.metric("total_pnl").value == b.metric("total_pnl").value and len(a.trades) == 2
    assert [x["id"] for x in client.get(f"/api/sessions/{demo}/runs").json()] == [str(other.run_id), made]
    assert client.get(f"/api/sessions/{demo}/runs").json()[1]["label"].endswith("· 2 trades")
    if still_open:
        refused = client.post(f"/api/sessions/{demo}/runs", json={"trades": still_open})
        assert refused.status_code == 422 and "at least one closed trade" in refused.json()["message"]
    assert client.post(f"/api/sessions/{demo}/runs", json={"trades": ["00000000-0000-0000-0000-000000000000"]}).status_code == 404


def test_a_ticket_is_checked_saved_closed_and_deleted(client, session):
    here = f"/api/sessions/{session}"
    checked = client.post("/api/tickets/check", json=ticket()).json()
    assert checked["problems"] == [] and [m["title"] for m in checked["messages"]] == ["New order", "Execution report"]
    key = client.post(f"{here}/tickets", json={"ticket": ticket()}).json()["key"]
    stored = client.get(f"{here}/trades/{key}/records").json()
    # What was shown before is what is stored. Only the time of sending, and with it the sum at the end, is newer
    def without_times(messages):
        return [[(f["tag"], f["value"]) for f in m["fields"] if f["tag"] not in ("52", "10")] for m in messages]
    assert without_times(stored) == without_times(checked["messages"])

    trade = client.get(f"{here}/trades/{key}").json()
    assert trade["row"]["status"] == "Open" and trade["closing"] == {"symbol": "AAPL", "side": "SELL", "quantity": "100", "broker": "My Broker", "strategy": "ORB-1"}
    leave = {**trade["closing"], "reference": "TP0123456789AC", "entry": order("238.30", "10:45:10")}
    assert client.post(f"{here}/tickets", json={"ticket": leave}).status_code == 201
    trade = client.get(f"{here}/trades/{key}").json()
    assert trade["row"]["status"] == "Closed" and trade["row"]["pnl"] == {"value": 18.0, "text": "+$18.00"} and trade["closing"] is None and len(trade["tickets"]) == 2
    for x in trade["tickets"]:
        assert client.delete(f"{here}/tickets/{x['id']}").status_code == 204
    assert client.get(f"{here}/blotter").json()["rows"] == [] and client.get(f"{here}/trades/{key}").status_code == 404
    assert client.delete(f"{here}/tickets/{trade['tickets'][0]['id']}").status_code == 404


def test_the_same_fill_is_a_question_and_not_an_error(client, session):
    here = f"/api/sessions/{session}/tickets"
    assert client.post(here, json={"ticket": CLOSED}).status_code == 201
    again = CLOSED | {"reference": "TP0123456789AD"}
    refused = client.post(here, json={"ticket": again})
    assert refused.status_code == 409 and refused.json()["code"] == "REPEAT_IMPORT" and "already has a fill" in refused.json()["message"]
    assert client.post(here, json={"ticket": again, "confirmRepeat": True}).status_code == 201
    twice = client.post(here, json={"ticket": again, "confirmRepeat": True})            # A second click sends the same ticket
    assert twice.status_code == 422 and "counted twice" in twice.json()["message"]
    [row] = client.get(f"/api/sessions/{session}/blotter").json()["rows"]
    assert row["quantity"]["text"] == "200"                                             # Two equal fills at the same time are one position


def test_the_messages_follow_an_unfinished_ticket(client):
    def shown(**entries):
        answer = client.post("/api/tickets/check", json={"side": "SELL_SHORT", "reference": REFERENCE, "entry": {}, **entries})
        assert answer.status_code == 200, answer.text
        return answer.json()["problems"], [{f["name"]: f["value"] for f in m["fields"]} for m in answer.json()["messages"]]
    problems, [report] = shown()
    assert "Symbol is required" in problems and report["Side"] == "5" and not {"Symbol", "LastPx", "OrderQty", "TransactTime"} & set(report)
    _, [report] = shown(symbol="msft", quantity="250")
    assert report["Symbol"] == "MSFT" and report["OrderQty"] == "250" and "LastPx" not in report
    _, [new, report] = shown(symbol="!!", entry={"orderTime": "2025-03-07T10:00:00", "price": "10.5", "orderType": "3", "stopPrice": "11"})
    assert "Symbol" not in report and report["LastPx"] == "10.5" and report["StopPx"] == "11" and new["TransactTime"] == "20250307-15:00:00.000"
    problems, messages = shown(broker="a|b")
    assert messages == [] and any("Broker" in p for p in problems)


@pytest.mark.parametrize("code", ALGORITHMS, ids=[a.name for a in ALGORITHMS.values()])
def test_every_algorithm_can_be_entered(client, session, code):
    texts = {"TIME": "10:00", "PERCENT": "10", "SHARES": "50", "MINUTES": "5", "TEXT": "Night Owl"}
    settings = {s.name: "11:00" if s.name == "EndTime" else s.choices[0] if s.choices else texts[s.kind.value] for s in ALGORITHMS[code].settings}
    entry = ticket()["entry"] | {"algorithm": code, "settings": settings, "price": "238.10"}
    saved = client.post(f"/api/sessions/{session}/tickets", json={"ticket": ticket(entry=entry)})
    assert saved.status_code == 201, saved.text
    [worked] = client.get(f"/api/sessions/{session}/trades/{saved.json()['key']}").json()["algorithms"]
    assert len(worked["settings"]) == len(settings) - ("Name" in settings)


@pytest.mark.parametrize("change", [
    {"quantity": "NaN"}, {"quantity": "-1"}, {"quantity": "1e400"}, {"side": "HOLD"}, {"reference": "x"}, {"symbol": "A" * 201}, {"extra": 1},
    {"entry": {"filledAt": "2025-03-07T10:00:00Z"}}, {"entry": {"orderType": "9"}}, {"entry": {"algorithm": "77"}}, {"entry": {"algorithm": "1", "settings": {"MaxPercent": "lots"}}},
    {"entry": {"algorithm": "1", "settings": {"StartTime": "25:00"}}}, {"entry": {"algorithm": "1002", "settings": {"Urgency": "Extreme"}}},
    {"entry": {"algorithm": "1", "settings": {"MaxPercent": "Infinity"}}}], ids=str)
def test_an_entry_that_the_website_would_never_send_is_refused(client, change):
    assert client.post("/api/tickets/check", json=ticket() | change).status_code == 422


def test_the_year_is_shown_when_it_is_in_doubt():
    now = datetime(2027, 1, 1, 12, tzinfo=UTC)
    shown = [short_time(x, "America/New_York", now) for x in (datetime(2026, 12, 28, 19, 35, tzinfo=UTC), datetime(2025, 12, 28, 19, 35, tzinfo=UTC), datetime(2026, 7, 1, 2, 5, tzinfo=UTC))]
    assert shown == ["28 Dec 14:35", "28 Dec 2025 14:35", "30 Jun 22:05"]
    assert typeset("from -28.9 to -$5 on 2026-12-11 in MR-2 and A-1") == "from −28.9 to −$5 on 2026-12-11 in MR-2 and A-1" and D("-1") < 0
