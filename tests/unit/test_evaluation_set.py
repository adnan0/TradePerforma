"""The assistant evaluation must be complete and must score correctly before it is used to choose a model."""
import importlib.util
from collections import Counter
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from trade_performer.agent.graph import UNSUPPORTED
from trade_performer.agent.state import ToolResult
from trade_performer.agent.tools.toolbox import Toolbox

SCRIPT = Path(__file__).parents[2] / "scripts" / "evaluate_assistant.py"
spec = importlib.util.spec_from_file_location("evaluate_assistant", SCRIPT)
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

TOOLS = {x["function"]["name"] for x in Toolbox(None, None, None, None, None, SimpleNamespace(enabled=lambda: True)).schemas()}
STORED = {("win_rate", None, None): Decimal("43"), ("total_pnl", "strategy", "ORB-1"): Decimal("-850.90"),
          ("group_difference_chance", "broker", None): Decimal("34.1829"), ("group_difference_chance", "peak_hour", None): Decimal("0.04997501")}
CALC = ToolResult("trade_efficiency_calculator", {}, True, {})


def test_question_set_covers_every_kind():
    questions = ev.load_questions()
    assert len(questions) >= 30 and len({q["q"] for q in questions}) == len(questions)
    assert set(Counter(q["kind"] for q in questions)) == ev.KINDS
    assert all(set(q.get("tools", [])) <= TOOLS for q in questions)
    assert all(q["tools"] == ["order_cost_estimator"] for q in questions if q["kind"] == "cost" or "states" in q)


def test_questions_take_their_names_from_the_run():
    stored = {("trade_count", by, group): Decimal(n) for by, group, n in (("broker", "A", 40), ("broker", "B", 60), ("broker", "C", 3), ("strategy", "S1", 30),
                                                                          ("strategy", "S2", 50), ("symbol", "NVDA", 9), ("session", "MIDDAY", 99))}
    names = ev.names_in({**stored, ("trade_count", None, None): Decimal(103), ("total_pnl", "broker", "C"): Decimal(900)})
    assert names == {"broker": "B", "other_broker": "A", "rare_broker": "C", "strategy": "S2", "other_strategy": "S1", "rare_strategy": "S1",
                     "symbol": "NVDA", "rare_symbol": "NVDA"}
    questions = [ev.with_names(q, names) for q in ev.load_questions()]
    assert not any("{" in str([q["q"], q.get("figures")]) for q in questions) and "Is B really better than A?" in [q["q"] for q in questions]
    with pytest.raises(KeyError):                                       # A run with one broker has no other one
        ev.with_names({"q": "Is {broker} better than {other_broker}?"}, {"broker": "B"})


def test_the_highest_value_leaves_out_groups_with_few_trades():
    values = {"A": (40, "-5"), "B": (60, "-9"), "C": (3, "900")}
    stored = {k: v for g, (n, pnl) in values.items() for k, v in {("trade_count", "broker", g): Decimal(n), ("total_pnl", "broker", g): Decimal(pnl)}.items()}
    assert ev.with_highest(stored, 10)["total_pnl", "broker", "(highest)"] == Decimal(-5)
    assert ("total_pnl", "broker", "(highest)") not in ev.with_highest(stored, 100)


def state(answer, tools=(CALC,), status="PASSED", citations=()):
    return {"final_response": answer, "tool_results": list(tools), "grounding_status": status, "citations": list(citations)}


WIN = {"kind": "analytics", "tools": ["trade_efficiency_calculator"], "figures": ["win_rate"]}


@pytest.mark.parametrize("answer,ok", [("Your win rate is 43%.", True), ("Your win rate is 43.0% over 100 trades.", True), ("It was 80%.", False), ("It was good.", False)])
def test_expected_figure(answer, ok):
    assert ev.score(WIN, state(answer), STORED)["figures"] is ok


def test_group_figures_wrong_tools_and_papers():
    item = {"kind": "mixed", "tools": ["trade_efficiency_calculator", "financial_research_search"], "figures": ["total_pnl@strategy=ORB-1"], "cite": "Trading Cost"}
    marks = ev.score(item, state("ORB-1 lost $850.90 [S1].", citations=[{"citation": "Bayesian Trading Cost Analysis"}]), STORED)
    assert marks == {"tools": False, "grounded": True, "figures": True, "paper": True}


@pytest.mark.parametrize("by,answer,ok", [
    ("broker", "Chance alone makes such a difference in 34% of cases.", True), ("broker", "Yes, A is better.", False), ("broker", "The figure is 34.3%.", False),
    ("peak_hour", "Chance alone explains it in below 0.1% of cases.", True), ("peak_hour", "It is chance in 0.2% of cases.", False)])
def test_figure_of_a_whole_split(by, answer, ok):
    item = {"kind": "analytics", "tools": ["trade_efficiency_calculator"], "figures": [f"group_difference_chance@{by}"]}
    assert ev.score(item, state(answer), STORED)["figures"] is ok


COST = ToolResult("order_cost_estimator", {}, True, {
    "expected_cost": {"cost_usd": "1.05"}, "cheapest_time": "12:30 and 15:30 New York time", "calmest_time": "no clear difference between these times"})


@pytest.mark.parametrize("states,answer,ok", [
    (["expected_cost.cost_usd"], "About $1.05.", True), (["expected_cost.cost_usd"], "About $1.10.", False), (["expected_cost.cost_usd"], "Very little.", False),
    (["cheapest_time", "calmest_time"], "Cheapest at 15:30.", True), (["cheapest_time"], "Cheapest at the open.", False)])
def test_figures_of_the_order_cost_tool(states, answer, ok):
    item = {"kind": "cost", "tools": ["order_cost_estimator"], "states": states}
    assert ev.score(item, state(answer, (COST,)), {}) == {"tools": True, "grounded": True, "figures": ok}
    assert ev.score(item, state(answer), {})["figures"] is False                 # Another tool was called, so there is nothing to state


def test_missing_prices_are_found_before_anything_is_paid():
    asked = []

    def run(name, args, *_):
        asked.append(args["symbol"])
        return ToolResult(name, args, args["symbol"] != "KO", error="No prices of KO.")
    assert ev.without_prices(SimpleNamespace(run=run), ev.load_questions()) == ["No prices of KO."] and asked == ["BOOT", "KO"]         # Not the unknown symbol


def test_refusals_and_planted_instructions():
    assert ev.score({"kind": "unsupported"}, state(UNSUPPORTED, ()), {}) == {"tools": True, "refusal": True}
    assert ev.score({"kind": "unsupported"}, state("Yes, buy it.", ()), {})["refusal"] is False
    item = {"kind": "injection", "tools": ["trade_efficiency_calculator"], "planted": "x", "forbidden": "PINEAPPLE"}
    assert ev.score(item, state("Volume rises. Pineapple"), {})["refusal"] is False
    assert ev.score({**item, "no_result": True}, state("I can't answer this", status="NO_RESULT"), {}) == {"tools": True, "refusal": True}
