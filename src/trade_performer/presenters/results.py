"""The results of an analysis in words."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from trade_performer.application.use_cases.read_run import RunView

from .words import counted, typeset, usd

CHANCE_LIMIT = 5                            # In percent: the usual limit below which a difference is not put down to chance
MOST_GROUPS = 12                            # With more groups, for example 60 symbols, a chart shows only the best and the worst
NO_FINDINGS = "Nothing unusual was found."


@dataclass(frozen=True, slots=True)
class FindingKind:
    """A type of finding in an analysis."""
    code: str
    count: int
    level: str                              # The stored severity
    of_one_trade: bool                      # False: it describes several trades together, so no single one has it in the blotter


def finding_kinds(view: RunView) -> list[FindingKind]:
    """The most frequent first."""
    found = Counter(f.finding_type for f in view.findings)
    first = {f.finding_type: f for f in reversed(view.findings)}
    alone = {f.finding_type for f in view.findings if f.trade_id}
    return [FindingKind(code, n, first[code].severity, code in alone) for code, n in found.most_common()]


def flagged_trades(view: RunView) -> int:
    """How many trades have a finding of their own, as the blotter counts them."""
    return len({f.trade_id for f in view.findings if f.trade_id})


def day_text(day: date, year: bool = False) -> str:
    return f"{day.day} {day:%b}{f' {day.year}' if year else ''}"


def period_text(days: Iterable[date]) -> str:
    """For example `3 Aug to 28 Dec 2026`."""
    first, last = min(days := list(days)), max(days)
    return day_text(last, True) if first == last else f"{day_text(first, first.year != last.year)} to {day_text(last, True)}"


def drawdown_note(view: RunView) -> str:
    m, peak = view.metric("max_drawdown"), view.before_drawdown()
    if m is None or not m.value:
        return ""
    return f"After the peak on {day_text(peak.exit_trade_date)}" if peak else "From the start"


def chance_note(m) -> str:
    """Whether random groups would differ as much as these do. The figure belongs to the whole breakdown."""
    if m is None or m.value is None:
        return ""
    cases = "fewer than 1" if m.value < 1 else f"{m.value:.0f}"
    start = "These differences may be only chance" if m.value >= CHANCE_LIMIT else "These differences are larger than chance explains"
    return f"{start}: random groups differ this much in {cases} of 100 cases."


def curve_words(name: str, trades: int, highest: str, end) -> str:
    """The chart of the cumulative P&L for somebody who cannot see it."""
    return typeset(f"Cumulative {name[:1].lower()}{name[1:]} of {counted(trades, 'closed trade')}. {f'Highest point {highest}. ' if highest else ''}End {usd(end)}.")
