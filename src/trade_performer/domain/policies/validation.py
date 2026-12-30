"""Turn one mapped source row into executions, or a list of errors (SRS Sections 7.5 and 7.6).

Nothing is repaired: a missing or invalid value is reported with the original text.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from uuid import uuid4
from zoneinfo import ZoneInfo

from ..enums import ExecutionType, ImportProfile, Side
from ..models import Execution, FieldError
from ..symbols import canonical_symbol

EXECUTION_FIELDS = ("symbol", "side", "quantity", "price", "executed_at")
ROUND_TRIP_FIELDS = ("symbol", "direction", "quantity", "entry_price", "exit_price", "entry_at", "exit_at")
OPTIONAL_FIELDS = ("order_id", "exec_id", "order_time", "order_type", "limit_price", "fees", "broker", "strategy_id", "trader",
                   "execution_type", "planned_stop_price", "planned_target_price", "currency", "security_type")
CANONICAL_FIELDS = tuple(dict.fromkeys(EXECUTION_FIELDS + ROUND_TRIP_FIELDS + OPTIONAL_FIELDS))

EQUITY_TYPES = {"CS", "PS", "ETF", "ADR", "STOCK", "STK", "EQUITY", "EQUITIES", "COMMON STOCK", "PREFERRED STOCK", "COMMON", "PREFERRED"}
DEFAULT_SIDES = {"BUY": Side.BUY, "B": Side.BUY, "BOUGHT": Side.BUY, "SELL": Side.SELL, "S": Side.SELL, "SOLD": Side.SELL,
                 "SELL_SHORT": Side.SELL_SHORT, "SELL SHORT": Side.SELL_SHORT, "SHORT": Side.SELL_SHORT, "SS": Side.SELL_SHORT}
MANUAL_WORDS, ALGO_WORDS = {"MANUAL", "M", "DISCRETIONARY"}, {"ALGO", "ALGORITHMIC", "A", "AUTO", "AUTOMATED"}
OCC_OPTION = re.compile(r"^[A-Z]{1,6}\s*\d{6}[CP]\d{8}$")
SYMBOL = re.compile(r"^[A-Z]{1,6}([./\- ][A-Z]{1,3}){0,2}$")           # A warrant of a share class has two suffixes: NE.WS.A
DATE_ONLY = re.compile(r"^\s*(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}|\d{8})\s*$")


@dataclass(frozen=True, slots=True)
class RowRules:
    profile: ImportProfile
    source_timezone: str | None = None
    datetime_format: str | None = None
    side_values: Mapping[str, str] = field(default_factory=dict)
    sell_may_open_short: bool = False


class _Row:
    def __init__(self, values: Mapping[str, str], rules: RowRules):
        self.values, self.rules, self.errors = values, rules, []

    def text(self, name: str) -> str | None:
        raw = self.values.get(name)
        text = "" if raw is None else str(raw).strip()
        return text or None

    def fail(self, name: str, code: str, reason: str) -> None:
        self.errors.append(FieldError(code, name, str(self.values.get(name) or ""), reason))

    def required(self, name: str) -> str | None:
        text = self.text(name)
        if text is None:
            self.fail(name, "MISSING_FIELD", f"{name} is required")
        return text

    def number(self, name: str, *, required: bool = False, positive: bool = True) -> Decimal | None:
        text = self.required(name) if required else self.text(name)
        if text is None:
            return None
        try:
            value = Decimal(text.replace(",", "").removeprefix("$"))
        except InvalidOperation:
            value = None
        if value is None or not value.is_finite():
            return self.fail(name, "INVALID_VALUE", f"{name} is not a number")
        if positive and value <= 0:
            return self.fail(name, "INVALID_VALUE", f"{name} must be greater than 0")
        return value

    def instant(self, name: str, *, required: bool = False) -> datetime | None:
        text = self.required(name) if required else self.text(name)
        if text is None:
            return None
        if DATE_ONLY.match(text):
            return self.fail(name, "INVALID_VALUE", f"{name} has a date but no time")
        try:
            value = (datetime.strptime(text, self.rules.datetime_format) if self.rules.datetime_format
                     else datetime.fromisoformat(text))
        except ValueError:
            return self.fail(name, "INVALID_VALUE", f"{name} is not a recognised date and time")
        if value.tzinfo is not None:
            return value.astimezone(UTC)
        if self.rules.source_timezone is None:
            return self.fail(name, "AMBIGUOUS_TIME", f"{name} has no timezone; choose the source timezone")
        return self._localise(name, value, ZoneInfo(self.rules.source_timezone))

    def _localise(self, name: str, value: datetime, tz: ZoneInfo) -> datetime | None:
        first, second = (value.replace(tzinfo=tz, fold=f) for f in (0, 1))
        utc = first.astimezone(UTC)
        if utc.astimezone(tz).replace(tzinfo=None) != value:
            return self.fail(name, "AMBIGUOUS_TIME", f"{name} does not exist because clocks moved forward")
        if first.utcoffset() != second.utcoffset():
            return self.fail(name, "AMBIGUOUS_TIME", f"{name} occurs twice because clocks moved back")
        return utc

    def symbol(self) -> str | None:
        text = self.required("symbol")
        if text is None:
            return None
        symbol = text.upper()
        if OCC_OPTION.match(symbol):
            return self.fail("symbol", "NON_EQUITY", "This is an option symbol; only US-listed equities are supported")
        if not SYMBOL.match(symbol):
            return self.fail("symbol", "INVALID_VALUE", "This is not a US equity symbol")
        return canonical_symbol(symbol)

    def side(self) -> Side | None:
        text = self.required("side")
        if text is None:
            return None
        custom = {k.upper(): Side(v) for k, v in self.rules.side_values.items()}
        side = custom.get(text.upper()) or DEFAULT_SIDES.get(text.upper())
        return side or self.fail("side", "INVALID_VALUE", "side must be BUY, SELL, or SELL_SHORT")

    def check_instrument(self) -> None:
        currency, kind = self.text("currency"), self.text("security_type")
        if currency and currency.upper() not in ("USD", "US$", "$"):
            self.fail("currency", "NON_USD", "Only US dollar trades are supported")
        if kind and kind.upper() not in EQUITY_TYPES:
            self.fail("security_type", "NON_EQUITY", "Only US-listed equities are supported")

    def execution_type(self) -> ExecutionType:
        text = (self.text("execution_type") or "").upper()
        return ExecutionType.MANUAL if text in MANUAL_WORDS else ExecutionType.ALGO if text in ALGO_WORDS else ExecutionType.UNKNOWN


def read_time(label: str, value: datetime, timezone: str) -> tuple[datetime | None, list[FieldError]]:
    """A single time that a person typed, in UTC. The same rules as for the times of a row."""
    row = _Row({label: value.isoformat()}, RowRules(ImportProfile.EXECUTION, timezone))
    return row.instant(label), row.errors


def validate_row(values: Mapping[str, str], rules: RowRules) -> tuple[list[Execution], list[FieldError]]:
    row = _Row(values, rules)
    symbol = row.symbol()
    row.check_instrument()
    quantity = row.number("quantity", required=True)
    common = dict(
        symbol=symbol, quantity=quantity, source_symbol=str(values.get("symbol") or ""),
        broker=row.text("broker"), strategy_id=row.text("strategy_id"), trader=row.text("trader"),
        execution_type=row.execution_type(), planned_stop_price=row.number("planned_stop_price"),
        planned_target_price=row.number("planned_target_price"),
    )
    fees = row.number("fees", positive=False)
    if rules.profile is ImportProfile.EXECUTION:
        side, price = row.side(), row.number("price", required=True)
        executed_at = row.instant("executed_at", required=True)
        order_time = row.instant("order_time")
        limit_price = row.number("limit_price")
        if executed_at and order_time and order_time > executed_at + timedelta(seconds=1):
            row.fail("order_time", "INVALID_VALUE", "The order time is after the execution time")
        if row.errors:
            return [], row.errors
        return [Execution(**common, side=side, price=price, executed_at=executed_at, fees=fees, order_time=order_time,
                          limit_price=limit_price, order_id=row.text("order_id"), exec_id=row.text("exec_id"),
                          sell_may_open_short=rules.sell_may_open_short)], []

    direction = (row.required("direction") or "").upper()
    if direction and direction not in ("LONG", "SHORT"):
        row.fail("direction", "INVALID_VALUE", "direction must be LONG or SHORT")
    entry_price, exit_price = row.number("entry_price", required=True), row.number("exit_price", required=True)
    entry_at, exit_at = row.instant("entry_at", required=True), row.instant("exit_at", required=True)
    if entry_at and exit_at and exit_at < entry_at:
        row.fail("exit_at", "INVALID_VALUE", "The exit is before the entry")
    if row.errors:
        return [], row.errors
    pair, long = uuid4(), direction == "LONG"
    # The row has one fee for the whole trade. It is carried by the exit so that the trade total is right.
    entry_fee = None if fees is None else Decimal(0)
    base = row.text("exec_id")
    return [
        Execution(**common, side=Side.BUY if long else Side.SELL_SHORT, price=entry_price, executed_at=entry_at, fees=entry_fee,
                  pair_id=pair, exec_id=f"{base}:entry" if base else None),
        Execution(**common, side=Side.SELL if long else Side.BUY, price=exit_price, executed_at=exit_at, fees=fees,
                  pair_id=pair, exec_id=f"{base}:exit" if base else None),
    ], []
