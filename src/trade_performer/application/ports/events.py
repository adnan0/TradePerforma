"""Ports for the historical events and for the switches of an administrator. The adapters are in `infrastructure/persistence/event_store.py`."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class HistoricalEvent:
    event_id: UUID
    name: str
    category: str
    start_date: date
    end_date: date
    description: str
    source_references: list[str]
    is_active: bool


class EventStore(Protocol):
    def event(self, event_id: UUID) -> HistoricalEvent | None: ...

    def active(self, name: str | None = None) -> list[HistoricalEvent]:
        """In order of time. `name`: only those whose name contains it."""


class FlagStore(Protocol):
    def flag(self, key: str) -> bool | None:
        """None: nobody has changed it yet."""

    def set_flag(self, key: str, value: bool) -> None: ...
