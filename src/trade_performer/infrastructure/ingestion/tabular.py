"""Read CSV and JSON into flat rows, and suggest a field mapping."""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field

from trade_performer.domain.enums import ImportProfile
from trade_performer.domain.policies.validation import CANONICAL_FIELDS, EXECUTION_FIELDS, ROUND_TRIP_FIELDS


class UnsupportedFormat(ValueError):
    """The file is not one of the documented shapes. The message is safe to show to the user."""


@dataclass(slots=True)
class SourceTable:
    columns: list[str]
    rows: list[tuple[int, dict[str, str]]]          # (row number in the source, values)
    profile: ImportProfile | None = None            # Set only when a JSON file declares it
    source_timezone: str | None = None


@dataclass(slots=True)
class MappingSuggestion:
    profile: ImportProfile
    mapping: dict[str, str] = field(default_factory=dict)       # canonical field -> source column
    ambiguous: dict[str, list[str]] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)


ALIASES = {
    "symbol": ("symbol", "ticker", "instrument", "stock"),
    "side": ("side", "action", "buysell", "transactiontype", "bs"),
    "direction": ("direction", "positiontype", "longshort", "position"),
    "quantity": ("quantity", "qty", "shares", "size", "filledqty", "volume"),
    "price": ("price", "fillprice", "executionprice", "avgprice", "lastpx"),
    "executed_at": ("executedat", "executiontime", "filltime", "timestamp", "datetime", "tradetime", "time", "date"),
    "entry_price": ("entryprice", "openprice", "buyprice"), "exit_price": ("exitprice", "closeprice", "sellprice"),
    "entry_at": ("entryat", "entrytime", "entrydate", "opentime", "opendate"),
    "exit_at": ("exitat", "exittime", "exitdate", "closetime", "closedate"),
    "order_id": ("orderid", "clordid", "ordernumber"), "exec_id": ("execid", "executionid", "tradeid", "fillid"),
    "order_time": ("ordertime", "submittedat", "placedat", "ordersubmitted"), "order_type": ("ordertype",),
    "limit_price": ("limitprice", "limit"), "fees": ("fees", "fee", "commission", "commissions", "totalfees"),
    "broker": ("broker", "account broker", "brokername"), "strategy_id": ("strategyid", "strategy", "algo", "strategyname"),
    "trader": ("trader", "tradername", "user"), "execution_type": ("executiontype", "manualalgo", "tradetype", "ordersource"),
    "planned_stop_price": ("plannedstopprice", "stoploss", "stopprice", "stop"),
    "planned_target_price": ("plannedtargetprice", "takeprofit", "target", "targetprice"),
    "currency": ("currency", "ccy"), "security_type": ("securitytype", "assetclass", "instrumenttype", "assettype"),
}


def _decode(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UnsupportedFormat("The file is not UTF-8 text. Export it again as UTF-8.") from exc


def read_csv(content: bytes) -> SourceTable:
    text = _decode(content)
    if not text.strip():
        raise UnsupportedFormat("The file is empty.")
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    header = [h.strip() for h in next(reader)]
    if len([h for h in header if h]) < 2:
        raise UnsupportedFormat("The first line must contain column names separated by commas, semicolons, or tabs.")
    if len(set(header)) != len(header):
        raise UnsupportedFormat("Two columns have the same name. Rename one and try again.")
    rows = [(reader.line_num, {h: v for h, v in zip(header, r + [""] * (len(header) - len(r)))}) for r in reader if any(c.strip() for c in r)]
    if not rows:
        raise UnsupportedFormat("The file has column names but no rows.")
    return SourceTable(header, rows)


def read_json(content: bytes) -> SourceTable:
    """Accept an object with `records`, a list of flat records, or one flat record per line."""
    text = _decode(content).strip()
    if not text:
        raise UnsupportedFormat("The file is empty.")
    profile = tz = None
    try:
        data = json.loads(text, parse_float=str, parse_int=str)
        if isinstance(data, dict) and "records" in data:
            profile, tz = data.get("profile"), data.get("source_timezone")
            data = data["records"]
        elif isinstance(data, dict):
            data = [data]
    except json.JSONDecodeError:
        try:
            data = [json.loads(line, parse_float=str, parse_int=str) for line in text.splitlines() if line.strip()]
        except json.JSONDecodeError as exc:
            raise UnsupportedFormat(f"This is not valid JSON (line {exc.lineno}, column {exc.colno}).") from exc
    if not isinstance(data, list) or not data:
        raise UnsupportedFormat("The file has no records.")
    for i, record in enumerate(data, 1):
        if not isinstance(record, dict) or any(isinstance(v, (dict, list)) for v in record.values()):
            raise UnsupportedFormat(f"Record {i} is not a flat set of fields. Nested records are not supported.")
    if profile is not None and profile not in ImportProfile.__members__:
        raise UnsupportedFormat("profile must be EXECUTION or ROUND_TRIP.")
    columns = list(dict.fromkeys(k for r in data for k in r))
    rows = [(i, {c: "" if r.get(c) is None else str(r[c]) for c in columns}) for i, r in enumerate(data, 1)]
    return SourceTable(columns, rows, ImportProfile(profile) if profile else None, tz)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def suggest_mapping(table: SourceTable, profile: ImportProfile | None = None) -> MappingSuggestion:
    """Suggest a mapping. A field that fits several columns is reported, not guessed."""
    columns = {c: _norm(c) for c in table.columns}
    exact: dict[str, str] = {}
    options: dict[str, list[str]] = {}
    for name in CANONICAL_FIELDS:
        same = [c for c, n in columns.items() if n == _norm(name)]
        if same:
            exact[name] = same[0]
            continue
        found = [c for c, n in columns.items() if n in {_norm(a) for a in ALIASES[name]}]
        if found:
            options[name] = found
    taken = set(exact.values())
    ambiguous = {}
    for name, found in options.items():
        free = [c for c in found if c not in taken]
        if len(free) == 1:
            exact[name] = free[0]
            taken.add(free[0])
        elif free:
            ambiguous[name] = free
    if profile is None:
        profile = table.profile or (ImportProfile.ROUND_TRIP if {"entry_price", "exit_price"} <= set(exact) else ImportProfile.EXECUTION)
    needed = EXECUTION_FIELDS if profile is ImportProfile.EXECUTION else ROUND_TRIP_FIELDS
    return MappingSuggestion(profile, exact, ambiguous, [f for f in needed if f not in exact and f not in ambiguous])


def apply_mapping(row: dict[str, str], mapping: dict[str, str]) -> dict[str, str]:
    return {name: row.get(column, "") for name, column in mapping.items() if column}
