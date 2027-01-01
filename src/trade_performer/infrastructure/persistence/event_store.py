"""Historical events and the switches of an administrator in PostgreSQL: the adapters for the ports `EventStore` and `FlagStore`."""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert

from trade_performer.application.ports.events import HistoricalEvent

from . import repository as repo
from . import tables as t
from .database import Database


class SqlEventStore:
    def __init__(self, db: Database):
        self._db = db

    def event(self, event_id: UUID) -> HistoricalEvent | None:
        with self._db.session() as s:
            return next(iter(repo.read(s, HistoricalEvent, t.HistoricalEvent, t.HistoricalEvent.event_id == event_id)), None)

    def active(self, name: str | None = None) -> list[HistoricalEvent]:
        x = t.HistoricalEvent
        with self._db.session() as s:
            return repo.read(s, HistoricalEvent, x, x.is_active, *([x.name.icontains(name, autoescape=True)] if name is not None else []), order_by=(x.start_date,))


class SqlFlagStore:
    def __init__(self, db: Database):
        self._db = db

    def flag(self, key: str) -> bool | None:
        with self._db.session() as s:
            row = s.get(t.FeatureSetting, key)
            return None if row is None else row.boolean_value

    def set_flag(self, key: str, value: bool) -> None:
        new = {"boolean_value": value, "updated_at": datetime.now(UTC), "updated_by": "maintainer"}
        with self._db.session() as s:
            s.execute(insert(t.FeatureSetting).values(setting_key=key, **new).on_conflict_do_update(index_elements=["setting_key"], set_=new))
            repo.audit(s, "maintainer", "SET_FLAG", key, "ON" if value else "OFF")
