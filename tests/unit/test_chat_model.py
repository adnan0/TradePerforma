"""The real Claude package against a local stand-in for the API. Nothing leaves this computer."""
import json
from uuid import uuid4

import pytest

from trade_performer.agent import graph
from trade_performer.agent.graph import HISTORY_CHARS, MESSAGE_CHARS, RESULT_CHARS, Assistant, recent, result_texts
from trade_performer.agent.state import ToolResult
from trade_performer.application.errors import LlmUnavailable
from trade_performer.infrastructure.config.settings import Settings
from trade_performer.infrastructure.llm.chat import make_chat_models

TOOL = {"type": "function", "function": {"name": "trade_efficiency_calculator", "description": "Results.",
                                         "parameters": {"type": "object", "properties": {"group_by": {"type": "string"}}}}}


class Tools:
    def schemas(self):
        return [TOOL]

    def run(self, name, args, session_id, run_id):
        return ToolResult(name, args, True, {"metrics": [{"metric_name": "win_rate", "value": "43.0", "unit": "PERCENT", "status": "OK", "sample_size": 100}]})


def models(api, **settings):
    return make_chat_models(Settings(database_url="postgresql+psycopg://unused", llm_provider="anthropic", llm_api_key="not-a-real-key", llm_base_url=api.url,
                                     **{"llm_model": "claude-opus-5-6", **settings}))


def ask(api, tools=None, history=(), **settings):
    return Assistant(models(api, **settings), tools or Tools()).answer("What is my win rate?", uuid4(), uuid4(), history)


def test_a_question_runs_through_the_claude_package(api):
    state = ask(api)
    assert state["final_response"] == api.answer and state["grounding_status"] == "PASSED"
    assert [r.tool for r in state["tool_results"]] == ["trade_efficiency_calculator"]
    assert len(api.requests) == 4                       # classify, plan, plan again, compose


def test_requests_avoid_what_current_claude_models_reject(api):
    ask(api)
    for path, headers, body in api.requests:
        assert path.startswith("/v1/messages") and body["model"] == "claude-opus-5-6"
        assert not {"temperature", "top_p", "top_k"} & set(body)
        assert body.get("tool_choice", {}).get("type") not in ("any", "tool")
        assert body.get("thinking", {}).get("type") in (None, "adaptive")
        assert body["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in headers["anthropic-beta"]


def test_tools_and_planning_prompt_are_cached(api):
    ask(api)
    marked = ["cache_control" in json.dumps(body.get("system")) for _, _, body in api.requests]
    assert marked == [False, True, True, False]
    first, second = (body for _, _, body in api.requests[1:3])
    assert first["tools"] == second["tools"] and first["system"] == second["system"]


@pytest.mark.parametrize("effort,longest", [("low", 3000), ("medium", 3000), ("high", 6000)])
def test_every_step_has_its_own_output_limit_and_effort(api, effort, longest):
    ask(api, llm_effort=effort)
    assert [(b["max_tokens"], b["output_config"]["effort"]) for _, _, b in api.requests] == [(1000, "low"), (1500, "low"), (1500, "low"), (longest, effort)]


def test_other_models_get_no_fallback(api):
    ask(api, llm_model="claude-haiku-5-5")
    assert all("fallbacks" not in b for _, _, b in api.requests)


def test_a_model_without_a_known_price_is_not_used(api):
    with pytest.raises(LlmUnavailable, match="price of claude-new"):
        models(api, llm_model="claude-new")


@pytest.mark.parametrize("stop", ["max_tokens", "refusal"])
def test_an_unfinished_answer_is_not_shown(api, stop):
    api.stop = stop
    state = ask(api)
    assert api.answer not in state["final_response"] and state["grounding_status"] == "FAILED"
    assert "43.0" in state["final_response"]            # The results themselves are still listed


# ---- limits on what is sent and on repeated requests
PASSAGES = [{"source_id": None, "citation": "Paper", "text": f"Passage {i}. " + "x" * 2300 + f" end{i}"} for i in range(6)]


class Papers(Tools):
    def run(self, name, args, session_id, run_id):
        return ToolResult(name, args, True, [dict(p) for p in PASSAGES], citations=[{"id": None, "chunk_id": str(i), "citation": "Paper"} for i in range(6)])


def test_passages_are_sent_in_full_only_to_the_step_that_writes(api):
    api.answer = "Volume is higher near the close [S1]."
    ask(api, Papers())
    plan_again, compose = (json.dumps(b["messages"]) for _, _, b in api.requests[2:])
    assert "Passage 5." in plan_again and "end5" not in plan_again and len(plan_again) < 4000
    assert all(f"end{i}" in compose for i in range(6))


def test_results_stay_within_the_length_limit_and_figures_come_first():
    papers = ToolResult("financial_research_search", {}, True, PASSAGES * 3, citations=[{"id": "S1"}] * 18)
    figures = ToolResult("trade_efficiency_calculator", {}, True, {"basis": "NET", "metrics": [{"metric_name": "win_rate", "value": "43.0"}] * 100})
    texts, missing = result_texts([papers, figures])
    shown = [json.loads(x) for x in texts]
    assert sum(map(len, texts)) <= RESULT_CHARS and shown[1]["result"] == figures.data                       # The order of the results does not change
    assert 0 < len(shown[0]["result"]) == 18 - missing and str(missing) in shown[0]["left_out"]
    huge = ToolResult("x", {}, True, {"text": "y" * RESULT_CHARS})
    assert "too long" in result_texts([huge])[0][0] and result_texts([huge])[1] == 1
    assert result_texts([figures]) == ([json.dumps({"tool": figures.tool, "result": figures.data})], 0)


def test_the_user_is_told_when_results_were_left_out(api):
    class Many(Papers):
        def run(self, *args):
            r = super().run(*args)
            r.data, r.citations = r.data * 3, [{"id": None, "chunk_id": str(i), "citation": "Paper"} for i in range(18)]
            return r
    api.answer = "Volume is higher near the close [S1]."
    assert any("left out" in w for w in ask(api, Many())["warnings"]) and ask(api, Papers())["warnings"] == []


def test_the_conversation_stays_within_the_length_limit(api):
    history = [{"role": r, "content": f"{r} {i} " + "z" * 1200} for i in range(8) for r in ("user", "assistant")]
    kept = recent(history)
    assert sum(len(m["content"]) for m in kept) <= HISTORY_CHARS and kept[0]["role"] == "user" and kept[-1] == history[-1]
    long = recent([{"role": "user", "content": "q"}, {"role": "assistant", "content": "a" * 9000}])
    assert len(long) == 2 and long[1]["content"] == "a" * MESSAGE_CHARS + " [shortened]"
    assert recent([]) == recent([{"role": "assistant", "content": "a"}]) == []
    ask(api, history=history)
    assert all(b["messages"][0]["role"] == "user" and len(json.dumps(b["messages"])) < HISTORY_CHARS + 2000 for _, _, b in api.requests)


def test_tools_are_chosen_at_most_three_times(api):
    class Endless(Tools):
        n = 0

        def run(self, name, args, session_id, run_id):
            self.n += 1
            return super().run(name, args, session_id, run_id)
    tools = Endless()
    m = models(api)

    class Plan:
        """Always asks for one more result."""
        _llm_type, count = "", 0

        def bind_tools(self, schemas):
            return self

        def invoke(self, messages):
            from langchain_core.messages import AIMessage
            Plan.count += 1
            return AIMessage("", tool_calls=[{"name": f"tool_{Plan.count}", "args": {}, "id": str(Plan.count)}])
    state = Assistant({**m, "plan": Plan()}, tools).answer("What is my win rate?", uuid4(), uuid4())
    assert Plan.count == tools.n == graph.MAX_ROUNDS == 3 and state["grounding_status"] == "PASSED"


def test_a_tool_request_that_was_cut_off_is_not_run(api):
    api.plan_stop = "max_tokens"
    state = ask(api)
    assert state["tool_results"] == [] and state["grounding_status"] == "NO_RESULT" and len(api.requests) == 2


def test_a_busy_service_is_asked_once_more(api, monkeypatch):
    monkeypatch.setattr(graph, "RETRY_WAIT", 0)
    api.errors = [(529, "Overloaded")]
    assert ask(api)["grounding_status"] == "PASSED" and len(api.requests) == 5
    api.requests.clear()
    api.errors = [(529, "Overloaded"), (529, "Overloaded")]
    with pytest.raises(LlmUnavailable, match="not available"):
        ask(api)
    assert len(api.requests) == 2


@pytest.mark.parametrize("status,message", [(400, "You have reached your specified API usage limits."), (400, "Your credit balance is too low to access the Anthropic API."),
                                            (429, "You have reached your API usage limits: your organization has crossed its threshold")])
def test_an_empty_account_is_explained_and_not_asked_again(api, status, message):
    api.errors = [(status, message)]
    with pytest.raises(LlmUnavailable, match="spend limit or has no credit"):
        ask(api)
    assert len(api.requests) == 1


def test_a_request_that_ran_out_of_time_is_not_repeated(api):
    api.errors, m = [1.0], models(api)
    m["classify"].default_request_timeout = 0.2
    with pytest.raises(LlmUnavailable):
        Assistant(m, Tools()).answer("What is my win rate?", uuid4(), uuid4())
    assert len(api.requests) == 1
