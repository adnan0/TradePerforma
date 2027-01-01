"""Results as plain data, for the database and for the language model."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID


def jsonable(value: Any) -> Any:
    """Decimals, dates, and UUIDs become text so that JSON keeps exact values."""
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    if isinstance(value, Enum):
        return value.value
    return str(value) if isinstance(value, (Decimal, UUID, date, datetime)) else value
