"""Load config/historical_events.yaml into the database. Safe to run again: it updates events by name."""
import yaml
from sqlalchemy import select

from trade_performer.infrastructure.config.settings import ROOT, get_settings
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database


def main() -> None:
    items = yaml.safe_load((ROOT / "config" / "historical_events.yaml").read_text(encoding="utf-8"))
    with Database(get_settings().database_url.get_secret_value()).session() as s:
        for x in items:
            row = s.scalar(select(t.HistoricalEvent).where(t.HistoricalEvent.name == x["name"])) or t.HistoricalEvent(name=x["name"])
            row.category, row.start_date, row.end_date, row.description = x["category"], x["start"], x["end"], x["description"]
            row.source_references, row.instruments, row.is_active = x["sources"], x.get("instruments", []), x["active"]
            s.add(row)
    print(f"{len(items)} events loaded, {sum(x['active'] for x in items)} active")


if __name__ == "__main__":
    main()
