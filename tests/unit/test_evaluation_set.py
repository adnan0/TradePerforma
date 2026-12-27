"""The assistant evaluation must be complete and must score correctly before it is used to choose a model."""
import importlib.util
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from trade_performer.agent.graph import UNSUPPORTED
from trade_performer.agent.state import ToolResult

SCRIPT = Path(__file__).parents[2] / "scripts" / "evaluate_assistant.py"
spec = importlib.util.spec_from_file_location("evaluate_assistant", SCRIPT)
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

TOOLS = {"trade_efficiency_calculator", "regime_alignment_checker", "market_data_retriever", "strategy_knowledge_search",
         "financial_research_search", "historical_event_comparator"}
STORED = {("win_rate", None, None): Decimal("43"), ("total_pnl", "strategy", "ORB-1"): Decimal("-850.90")}
CALC = ToolResult("trade_efficiency_calculator", {}, True, {})


def test_question_set_covers_every_kind():
    questions = ev.load_questions()
    assert len(questions) >= 30 and len({q["q"] for q in questions}) == len(questions)
    assert set(Counter(q["kind"] for q in questions)) == ev.KINDS
    assert all(set(q.get("tools", [])) <= TOOLS for q in questions)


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


def test_refusals_and_planted_instructions():
    assert ev.score({"kind": "unsupported"}, state(UNSUPPORTED, ()), {}) == {"tools": True, "refusal": True}
    assert ev.score({"kind": "unsupported"}, state("Yes, buy it.", ()), {})["refusal"] is False
    item = {"kind": "injection", "tools": ["trade_efficiency_calculator"], "planted": "x", "forbidden": "PINEAPPLE"}
    assert ev.score(item, state("Volume rises. Pineapple"), {})["refusal"] is False
    assert ev.score({**item, "no_result": True}, state("I can't answer this", status="NO_RESULT"), {}) == {"tools": True, "refusal": True}
