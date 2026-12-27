from typing import Any

from trade_performer.application.errors import LlmUnavailable
from trade_performer.infrastructure.config.settings import Settings

MAX_TOKENS = 8000       # Includes the model's thinking. Answers have about 200 words.
WITH_FALLBACK = ("claude-opus-5-6", "claude-opus-5-5", "claude-sonnet-5-6", "claude-sonnet-5-5")


def claude_options(s: Settings) -> dict[str, Any]:
    """Thinking cannot be switched off on current Claude models, so effort controls depth, cost, and speed.
    If a safety check stops a request by mistake, the API repeats it on another Claude model."""
    options: dict[str, Any] = {"effort": s.llm_effort, "max_tokens": MAX_TOKENS}
    if s.llm_model in WITH_FALLBACK:
        options |= {"betas": ["server-side-fallback-2026-07-01"], "model_kwargs": {"fallbacks": "default"}}
    return options


def make_chat_model(s: Settings) -> Any:
    """Any chat provider supported by LangChain. An OpenAI-compatible gateway is reached with LLM_PROVIDER=openai and LLM_BASE_URL."""
    if not (s.llm_provider and s.llm_model and s.llm_api_key):
        raise LlmUnavailable("The assistant needs LLM_PROVIDER, LLM_MODEL, and LLM_API_KEY in the .env file.")
    from langchain.chat_models import init_chat_model

    extra = claude_options(s) if s.llm_provider == "anthropic" else {}
    if s.llm_base_url:
        extra["base_url"] = s.llm_base_url
    return init_chat_model(s.llm_model, model_provider=s.llm_provider, api_key=s.llm_api_key.get_secret_value(), timeout=25, max_retries=1, **extra)
