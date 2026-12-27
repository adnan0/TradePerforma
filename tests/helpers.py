from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from trade_performer.domain.enums import Side
from trade_performer.domain.models import Execution

FIXTURES = Path(__file__).parent / "fixtures"


def utc(day: int, hour: int, minute: int = 0, second: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


def fill(symbol, side, qty, price, at, fees="0", clock=None, **extra) -> Execution:
    e = Execution(symbol, Side(side), Decimal(str(qty)), Decimal(str(price)), at,
                  fees=None if fees is None else Decimal(str(fees)), **extra)
    return clock.stamp(e) if clock else e
