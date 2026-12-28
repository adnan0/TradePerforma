from typing import Any

from trade_performer.application.errors import LlmUnavailable
from trade_performer.infrastructure.config.settings import Settings

from .budget import PRICES, Budget

# Longest reply of each step in tokens, with the model's thinking. A reply that reaches the limit is cut off and not used, so these leave room.
# Sorting a question and choosing tools need little thought. LLM_EFFORT applies to writing the answer, which has about 200 words.
MAX_OUTPUT = {"classify": 1000, "plan": 1500, "compose": 3000}
WITH_FALLBACK = ("claude-opus-5-6", "claude-opus-5-5", "claude-sonnet-5-6", "claude-sonnet-5-5")


def step_options(s: Settings, step: str) -> dict[str, Any]:
    """Thinking cannot be switched off on current Claude models, so effort controls depth, cost, and speed.
    If a safety check stops a request by mistake, the API repeats it on another Claude model."""
    longest = MAX_OUTPUT[step] * (2 if step == "compose" and s.llm_effort == "high" else 1)
    options: dict[str, Any] = {"max_tokens": longest, "tags": [f"step:{step}", f"max:{longest}"]}
    if s.llm_provider == "anthropic":
        options["effort"] = s.llm_effort if step == "compose" else "low"
        if s.llm_model in WITH_FALLBACK:
            options |= {"betas": ["server-side-fallback-2026-07-01"], "model_kwargs": {"fallbacks": "default"}}
    if s.llm_base_url:
        options["base_url"] = s.llm_base_url
    return options


def make_chat_models(s: Settings, budget: Budget | None = None) -> dict[str, Any]:
    """One model per step, each with its own limits. Any chat provider supported by LangChain works.
    An OpenAI-compatible gateway is reached with LLM_PROVIDER=openai and LLM_BASE_URL.
    The package must not repeat requests itself: a repeated request that ran out of time could be charged twice without being counted."""
    if not (s.llm_provider and s.llm_model and s.llm_api_key):
        raise LlmUnavailable("The assistant needs LLM_PROVIDER, LLM_MODEL, and LLM_API_KEY in the .env file.")
    if s.llm_provider == "anthropic" and s.llm_model not in PRICES:
        raise LlmUnavailable(f"The price of {s.llm_model} is not known, so its cost cannot be limited. Add it to PRICES in infrastructure/llm/budget.py.")
    from langchain.chat_models import init_chat_model

    return {step: init_chat_model(s.llm_model, model_provider=s.llm_provider, api_key=s.llm_api_key.get_secret_value(), timeout=40, max_retries=0,
                                  callbacks=[budget] if budget else None, **step_options(s, step)) for step in MAX_OUTPUT}
