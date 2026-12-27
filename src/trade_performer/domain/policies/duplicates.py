"""Ordered duplicate rules (SRS Section 7.6)."""
from __future__ import annotations

from collections.abc import Iterable

from ..enums import RecordStatus
from ..models import Execution


def confirmed_key(e: Execution) -> tuple | None:
    return None if e.exec_id is None else (e.broker, e.exec_id, e.trade_date)


def candidate_key(e: Execution) -> tuple:
    return (e.symbol, e.side, e.quantity, e.price, e.executed_at, e.broker, e.order_id)


class DuplicateChecker:
    """Compares each execution with stored ones and with those already seen in this import."""

    def __init__(self, stored: Iterable[Execution] = ()):
        self._confirmed: set[tuple] = set()
        self._candidates: set[tuple] = set()
        for e in stored:
            self._remember(e)

    def _remember(self, e: Execution) -> None:
        key = confirmed_key(e)
        if key is not None:
            self._confirmed.add(key)
        self._candidates.add(candidate_key(e))

    def check(self, e: Execution) -> RecordStatus:
        key = confirmed_key(e)
        if key is not None:
            status = RecordStatus.DUPLICATE if key in self._confirmed else RecordStatus.ACCEPTED
        else:
            status = RecordStatus.CANDIDATE if candidate_key(e) in self._candidates else RecordStatus.ACCEPTED
        self._remember(e)
        return status
