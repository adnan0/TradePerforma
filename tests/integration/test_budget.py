"""The real Claude package, a local stand-in for the API, and the test database. Nothing leaves this computer and nothing is spent."""
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from trade_performer.agent.graph import Assistant
from trade_performer.agent.state import ToolResult
from trade_performer.application.errors import BudgetReached, LlmUnavailable
from trade_performer.application.use_cases.ask_assistant import AskAssistant
from trade_performer.infrastructure.config.settings import Settings
from trade_performer.infrastructure.llm.budget import Budget
from trade_performer.infrastructure.llm.chat import make_chat_models
from trade_performer.infrastructure.persistence.tables import AuditEvent

pytestmark = pytest.mark.db
USAGE = {"input_tokens": 1000, "cache_creation_input_tokens": 2000, "cache_read_input_tokens": 3000, "output_tokens": 400,
         "cache_creation": {"ephemeral_5m_input_tokens": 2000, "ephemeral_1h_input_tokens": 0}, "output_tokens_details": {"thinking_tokens": 150}}
REPLY = Decimal("0.0226")          # (1,000 x 4 + 2,000 x 5 + 3,000 x 0.20 + 400 x 20) / 1,000,000


class Tools:
    def schemas(self):
        return [{"type": "function", "function": {"name": "trade_efficiency_calculator", "description": "Results.", "parameters": {"type": "object", "properties": {}}}}]

    def run(self, name, args, session_id, run_id):
        return ToolResult(name, args, True, {"metrics": [{"metric_name": "win_rate", "value": "43.0", "unit": "PERCENT", "status": "OK", "sample_size": 100}]})


@pytest.fixture
def make(db, api):
    api.usage = USAGE

    def build(per_day="1", in_total="5", timeout=None):
        budget = Budget(db, "claude-opus-5-6", Decimal(per_day), Decimal(in_total))
        models = make_chat_models(Settings(database_url="postgresql+psycopg://unused", llm_provider="anthropic", llm_model="claude-opus-5-6", llm_api_key="not-a-real-key",
                                           llm_base_url=api.url), budget)
        if timeout:
            models["compose"].default_request_timeout = timeout
        return budget, AskAssistant(db, lambda: Assistant(models, Tools()), budget.check)
    return build


def calls(db):
    with db.session() as s:
        return [e.details for e in s.scalars(select(AuditEvent).where(AuditEvent.action == "LLM_CALL").order_by(AuditEvent.created_at))]


def test_every_reply_is_stored_with_its_cost(db, make, session_id):
    budget, ask = make()
    assert ask.execute(session_id, None, "What is my win rate?").grounding_status == "PASSED"
    stored = calls(db)
    assert [c["step"] for c in stored] == ["classify", "plan", "plan", "compose"]
    assert stored[3] == {"step": "compose", "input": 1000, "cache_write": 2000, "cache_read": 3000, "output": 400, "thinking": 150, "stop": "end_turn", "cost_usd": float(REPLY)}
    assert budget.used() == (4 * REPLY, 4 * REPLY) and budget.dollars == pytest.approx(float(4 * REPLY))


@pytest.mark.parametrize("limits,name", [({"per_day": "0.05"}, "LLM_DAILY_BUDGET"), ({"in_total": "0.05"}, "LLM_TOTAL_BUDGET")])
def test_no_new_question_starts_once_a_limit_is_reached(db, api, make, session_id, limits, name):
    _, ask = make(**limits)
    ask.execute(session_id, None, "What is my win rate?")            # Costs 0.09. It has started, so it is finished.
    with pytest.raises(BudgetReached, match=name):
        ask.execute(session_id, None, "And my average loss?")
    _, restarted = make(**limits)
    with pytest.raises(BudgetReached, match=name):
        restarted.execute(session_id, None, "And my average loss?")
    assert len(api.requests) == 4


def test_a_new_day_starts_again_but_the_total_stays(db, make, session_id):
    budget, ask = make(per_day="0.05", in_total="0.15")
    ask.execute(session_id, None, "What is my win rate?")
    with db.session() as s:
        for e in s.scalars(select(AuditEvent)):
            e.created_at -= timedelta(days=1)
    assert budget.used() == (0, 4 * REPLY)
    ask.execute(session_id, None, "What is my win rate?")
    with pytest.raises(BudgetReached, match="LLM_TOTAL_BUDGET"):
        ask.execute(session_id, None, "What is my win rate?")


def test_a_request_that_ran_out_of_time_counts_with_its_longest_reply(db, api, make, session_id):
    budget, ask = make(timeout=0.2)
    api.errors = [0, 0, 0, 1.0]
    with pytest.raises(LlmUnavailable):
        ask.execute(session_id, None, "What is my win rate?")
    assert calls(db)[-1] | {"cost_usd": 0} == {"step": "compose", "input": 0, "cache_write": 0, "cache_read": 0, "output": 3000, "thinking": None, "stop": "timeout", "cost_usd": 0}
    assert budget.used()[0] == 3 * REPLY + Decimal("0.06") and len(api.requests) == 4
