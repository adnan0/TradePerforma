"""What the assistant costs. Every reply is stored with its price, and no new question starts once a limit is reached."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.exceptions import ModelTimeoutError
from sqlalchemy import Numeric, cast, func, select

from trade_performer.application.errors import BudgetReached
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence.database import Database
from trade_performer.infrastructure.persistence.tables import AuditEvent

# US dollars per million tokens on 2026-12-28: input, cache write, cache read, output. https://platform.claude.com/docs/en/about-claude/pricing
PRICES = {"claude-opus-5-6": (4, 5, 0.20, 20), "claude-opus-5-5": (4, 5, 0.20, 20), "claude-opus-5": (5, 6.25, 0.50, 25), "claude-opus-4-8": (5, 6.25, 0.50, 25),
          "claude-sonnet-5-6": (2, 2.5, 0.10, 10), "claude-sonnet-5-5": (2, 2.5, 0.10, 10), "claude-sonnet-5": (2, 2.5, 0.20, 10),
          "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50)}
ACTION = "LLM_CALL"
COUNTS = ("input", "cache_write", "cache_read", "output")


class Budget(BaseCallbackHandler):
    """Attached to the language model, so it sees every reply. A question that has started is always finished."""

    def __init__(self, db: Database, model: str | None, per_day: Decimal, in_total: Decimal):
        self._db, self._model, self.per_day, self.in_total = db, model or "", per_day, in_total
        self.calls: list[dict[str, Any]] = []           # Since the program started

    @property
    def tracked(self) -> bool:
        return self._model in PRICES

    @property
    def dollars(self) -> float:
        return sum(c["cost_usd"] for c in self.calls)

    def used(self) -> tuple[Decimal, Decimal]:
        """US dollars since 00:00 UTC, and since counting began."""
        cost, today = cast(AuditEvent.details["cost_usd"].astext, Numeric), datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        with self._db.session() as s:
            day, total = s.execute(select(func.sum(cost).filter(AuditEvent.created_at >= today), func.sum(cost)).where(AuditEvent.action == ACTION)).one()
        return day or Decimal(0), total or Decimal(0)

    def check(self) -> None:
        today, total = self.used()
        if total >= self.in_total:
            raise BudgetReached(f"The assistant has reached its total limit of {self.in_total} US dollars. To continue, raise LLM_TOTAL_BUDGET in the .env file "
                                "and restart the app. The other pages still work.")
        if today >= self.per_day:
            raise BudgetReached(f"The assistant has reached its daily limit of {self.per_day} US dollars. It continues after 00:00 UTC, or when you raise "
                                "LLM_DAILY_BUDGET in the .env file and restart the app. The other pages still work.")

    # ---- called by LangChain
    def on_llm_end(self, response: Any, *, tags: list[str] | None = None, **kwargs: Any) -> None:
        message = response.generations[0][0].message
        about = {**(response.llm_output or {}), **message.response_metadata}
        u = message.usage_metadata or {}
        details = u.get("input_token_details") or {}
        read = details.get("cache_read") or 0
        write = (details.get("cache_creation") or 0) + sum(v or 0 for k, v in details.items() if k.startswith("ephemeral_"))
        tokens = u.get("input_tokens", 0) - read - write, write, read, u.get("output_tokens", 0)
        self._save(about.get("model_name") or self._model, tokens, tags, thinking=(u.get("output_token_details") or {}).get("reasoning"),
                   stop=about.get("stop_reason") or about.get("finish_reason"))

    def on_llm_error(self, error: BaseException, *, tags: list[str] | None = None, **kwargs: Any) -> None:
        """A request that ran out of time may still be charged, so it counts with the longest reply it could have had."""
        if isinstance(error, ModelTimeoutError):
            longest = next((int(x[4:]) for x in tags or [] if x.startswith("max:")), 0)
            self._save(self._model, (0, 0, 0, longest), tags, thinking=None, stop="timeout")

    def _save(self, model: str, tokens: tuple[int, ...], tags: list[str] | None, **about: Any) -> None:
        prices = PRICES.get(model) or PRICES.get(self._model) or (0, 0, 0, 0)
        step = next((x[5:] for x in tags or [] if x.startswith("step:")), None)
        call = {"step": step, **dict(zip(COUNTS, tokens)), **about, "cost_usd": round(sum(n * p for n, p in zip(tokens, prices)) / 1e6, 6)}
        self.calls.append(call)
        with self._db.session() as s:
            repo.audit(s, "assistant", ACTION, model, "OK" if about["stop"] != "timeout" else "TIMEOUT", **call)
