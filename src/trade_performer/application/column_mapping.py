"""Which column of a file holds which value."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from trade_performer.domain.enums import ImportProfile
from trade_performer.domain.policies.validation import CANONICAL_FIELDS, EXECUTION_FIELDS, ROUND_TRIP_FIELDS

from .ports.files import SourceTable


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
