"""The real Claude package against a local stand-in for the API. Nothing leaves this computer."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

import pytest

from trade_performer.agent.graph import Assistant
from trade_performer.agent.state import ToolResult
from trade_performer.infrastructure.config.settings import Settings
from trade_performer.infrastructure.llm.chat import make_chat_model

TOOL = {"type": "function", "function": {"name": "trade_efficiency_calculator", "description": "Results.",
                                         "parameters": {"type": "object", "properties": {"group_by": {"type": "string"}}}}}


class Tools:
    def schemas(self):
        return [TOOL]

    def run(self, name, args, session_id, run_id):
        return ToolResult(name, args, True, {"metrics": [{"metric_name": "win_rate", "value": "43.0", "unit": "PERCENT", "status": "OK", "sample_size": 100}]})


@pytest.fixture
def api():
    """Answers like the Messages API and keeps every request. `answer` and `stop` set the final reply."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            server.requests.append((self.path, dict(self.headers), body))
            stop, thinking = "end_turn", {"type": "thinking", "thinking": "", "signature": "x"}
            if "format" in body.get("output_config", {}):
                content = [{"type": "text", "text": '{"intent": "ANALYTICS", "clarification": null}'}]
            elif "tools" in body and "tool_result" not in json.dumps(body["messages"]):
                stop, content = "tool_use", [{"type": "tool_use", "id": "toolu_1", "name": "trade_efficiency_calculator", "input": {}}]
            elif "tools" in body:
                content = [{"type": "text", "text": "done"}]
            else:
                stop, content = server.stop, [{"type": "text", "text": server.answer}]
            reply = json.dumps({"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "content": [thinking, *content],
                                "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 5}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.requests, server.answer, server.stop = [], "Your win rate is 43.0% over 100 trades.", "end_turn"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def ask(api, **settings):
    s = Settings(database_url="postgresql+psycopg://unused", llm_provider="anthropic", llm_api_key="not-a-real-key", llm_base_url=f"http://127.0.0.1:{api.server_port}",
                 **{"llm_model": "claude-opus-5-6", **settings})
    return Assistant(make_chat_model(s), Tools()).answer("What is my win rate?", uuid4(), uuid4())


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
        assert body["output_config"]["effort"] == "medium" and body["max_tokens"] == 8000
        assert body["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in headers["anthropic-beta"]


def test_tools_and_planning_prompt_are_cached(api):
    ask(api)
    marked = ["cache_control" in json.dumps(body.get("system")) for _, _, body in api.requests]
    assert marked == [False, True, True, False]
    first, second = (body for _, _, body in api.requests[1:3])
    assert first["tools"] == second["tools"] and first["system"] == second["system"]


def test_effort_is_a_setting_and_other_models_get_no_fallback(api):
    ask(api, llm_model="claude-haiku-5-5", llm_effort="low")
    assert all(b["output_config"]["effort"] == "low" and "fallbacks" not in b for _, _, b in api.requests)


@pytest.mark.parametrize("stop", ["max_tokens", "refusal"])
def test_an_unfinished_answer_is_not_shown(api, stop):
    api.stop = stop
    state = ask(api)
    assert api.answer not in state["final_response"] and state["grounding_status"] == "FAILED"
    assert "43.0" in state["final_response"]            # The results themselves are still listed
