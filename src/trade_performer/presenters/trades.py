"""The trades of the blotter in words."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from trade_performer.application.use_cases.blotter import UNMATCHED, BlotterRow
from trade_performer.application.use_cases.run_analysis import TradeAnalysis, TradeCheck
from trade_performer.domain.enums import Side

from .words import counted, local_time, value_text

STATUS = {"CLOSED": "Closed", "OPEN": "Open", UNMATCHED: "Unmatched"}
AROUND = timedelta(minutes=30)                          # Of the price chart: the same window as the timing scores
MEASURES = (("Efficiency score", "efficiency_score"), ("Arrival slippage", "arrival_slippage_bps"), ("Price improvement", "price_improvement_bps"),
            ("Entry timing", "entry_timing_score"), ("Exit timing", "exit_timing_score"), ("Planned risk/reward", "planned_risk_reward"))
TIMING_NOTE = "Timing compares each fill with prices up to 30 minutes later. Those prices were not known at the time, so it describes the past and is not a signal."
NO_FEES = "At least one fill has no fee, so there is no net result"
NO_CHART = "There is no price chart, because this provider's prices may be used in calculations but not shown."
NO_EXPECTED_COST = "No expected cost is available."


@dataclass(frozen=True, slots=True)
class PricePoint:
    minute: float                                       # Of the day, as a number for the axis
    time: str
    close: float
    high: float
    low: float


@dataclass(frozen=True, slots=True)
class FillMark:
    minute: float
    time: str
    price: float
    quantity: float
    side: str
    label: str                                          # `Entry` or `Exit`. Only the first fill of each kind is named


@dataclass(frozen=True, slots=True)
class DayChart:
    day: str
    points: list[PricePoint]
    fills: list[FillMark]


def minute_of_day(at: datetime, zone: str) -> float:
    hour, minute, second = map(int, local_time(at, zone, "%H %M %S").split())
    return hour * 60 + minute + second / 60


def day_charts(r: TradeAnalysis, zone: str) -> list[DayChart]:
    """One chart for the day of the first fill and one for the day of the last fill, where the prices are known and may be shown."""
    fills = [(f, role) for role, group in (("Entry", r.trade.entries), ("Exit", r.trade.exits)) for f in group]
    days = sorted({local_time(f.execution.executed_at, zone, "%Y-%m-%d") for f, _ in fills})
    out = []
    for day in dict.fromkeys((days[0], days[-1])):
        mine = [(f, role) for f, role in fills if local_time(f.execution.executed_at, zone, "%Y-%m-%d") == day]
        times = [f.execution.executed_at for f, _ in mine]
        bars = [b for b in r.bars if min(times) - AROUND <= b.start < max(times) + AROUND]
        if len(bars) < 2:
            continue
        points = [PricePoint(minute_of_day(end, zone), local_time(end, zone, "%H:%M"), float(b.close), float(b.high), float(b.low))
                  for b in bars for end in [b.start + timedelta(minutes=1)]]                         # A closing price belongs to the end of its minute
        named, marks = set(), []
        for f, role in mine:
            e = f.execution
            marks.append(FillMark(minute_of_day(e.executed_at, zone), local_time(e.executed_at, zone, "%H:%M:%S"), float(e.price), float(f.quantity), side_text(e.side),
                                  "" if role in named else role))
            named.add(role)
        out.append(DayChart(day, points, marks))
    return out


def chart_note(r: TradeAnalysis, drawn: bool) -> str:
    """Under the charts: where the prices come from. Without a chart: why there is none, when the prices are known."""
    source = next((s for s in r.sources if s.interval.value == "1m"), None)
    if source is None:
        return ""
    if not drawn:
        return NO_CHART
    return f"Line: price at the end of each minute, in New York time. Band: lowest to highest price. Source: {source.provider}, {source.coverage_label}."


def run_label(started_at: datetime, filters: Mapping[str, Any], zone: str) -> str:
    """A stored analysis in a list: when it was started, and what it was limited to."""
    period = f" · {filters.get('start', 'start')} to {filters.get('end', 'end')}" if filters.get("start") or filters.get("end") else ""
    other = f" · {counted(len(filters['trades']))}" if filters.get("trades") else " · filtered" if set(filters) - {"start", "end"} else ""
    return f"{local_time(started_at, zone, '%Y-%m-%d %H:%M:%S')}{period}{other}"


def worked_by(row: BlotterRow) -> list[str]:
    """How the orders of a trade were worked: the algorithm by name where the source names it, otherwise only manual or algorithmic."""
    return list(dict.fromkeys(a.name if a else value_text(f.execution.execution_type.value) for f, a in zip(row.fills, row.algorithms)))


def execution_names(row: BlotterRow) -> list[str]:
    """What the filter for the execution finds a trade by: the algorithms by name, and manual or algorithmic."""
    return list(dict.fromkeys([*worked_by(row), *(value_text(f.execution.execution_type.value) for f in row.fills)]))


def in_short(c: TradeCheck | None) -> list[str]:
    """The findings of one trade by name, for the table and its filter."""
    if c is None:
        return ["Not checked"]
    return list(dict.fromkeys(value_text(f.finding_type.value) for f in c.findings)) or ["None" if c.has_prices else "Prices missing"]


def side_text(side: Side) -> str:
    return side.value.replace("_", " ").capitalize()


def nothing_found(c: TradeCheck) -> str:
    """Stands in place of the findings when there are none, so that such a trade is not taken for one that nobody looked at."""
    if not c.has_prices:
        return "Market prices are missing, so only a part of the rules could be applied."
    return f"Nothing unusual was found{' in this trade alone' if c.patterns else ''}."


def unmatched_advice(row: BlotterRow) -> str:
    """What to do about a sell that closes nothing. The name of the button stands between two stars on each side."""
    return ("To give this sell a result, enter the purchase with **New trade**, with the same broker and strategy, or import the file that contains it."
            + (" If the broker or the strategy of the sell is wrong, delete the ticket below and enter it again." if row.tickets else ""))
