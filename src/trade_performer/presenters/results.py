"""The results of an analysis in words."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date
from typing import Any

from trade_performer.application.use_cases.read_run import RunView

from .costs import cost_check
from .words import WARNING_TEXT, counted, local_time, sentence, typeset, usd, value_text

CHANCE_LIMIT = 5                            # In percent: the usual limit below which a difference is not put down to chance
MOST_GROUPS = 12                            # With more groups, for example 60 symbols, a chart shows only the best and the worst
NO_FINDINGS = "Nothing unusual was found."
# What the results can be broken down by: stored name -> name on screen
BREAKDOWNS = {"strategy": "Strategy", "broker": "Broker", "session": "Time of day", "peak_hour": "Peak and off-peak hours", "regime": "Market trend",
              "strategy_regime": "Strategy and market trend", "execution_type": "Manual and algorithmic", "direction": "Direction", "symbol": "Symbol"}
RULES = {"max_loss_per_trade": "loss limit per trade", "max_position_value": "limit for the value of a position", "allowed_sessions": "allowed trading hours"}
Groups = list[tuple[str, Mapping[str, Any]]]                            # The stored value of each group with its figures by name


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


def chance_text(m) -> tuple[str, str] | None:
    """The same in full, for a breakdown of its own: what it means, and how it was found."""
    if m is None or m.value is None:
        return None
    cases = "fewer than 1" if m.value < 1 else f"{m.value:.0f}"
    if m.value >= CHANCE_LIMIT:
        return ("The difference in average P&L per trade may be only chance.",
                f"If the same {counted(m.sample_size)} were dealt out to these groups at random, the averages would differ at least this much in {cases} of 100 cases. "
                "Collect more trades before you change anything because of it.")
    return ("The averages of these groups differ more than chance explains.",
            f"If the same {counted(m.sample_size)} were dealt out to these groups at random, a difference this large would appear in {cases} of 100 cases. This does not say why they differ.")


def breakdown(view: RunView, by: str) -> tuple[Groups, Any]:
    """The groups that have closed trades, the best result first, and how often chance alone makes such a difference between them."""
    stored = view.groups(by)
    chance = stored.pop(None, {}).get("group_difference_chance")
    return sorted(((g, m) for g, m in stored.items() if m["trade_count"].sample_size), key=lambda x: -x[1]["total_pnl"].value), chance


def breakdown_notes(view: RunView, by: str, groups: Groups) -> list[str]:
    """What limits a comparison of these groups."""
    minimum, notes = view.run.parameters["config"]["sample"]["min_group"], []
    if small := [value_text(g) for g, m in groups if m["trade_count"].sample_size < minimum]:
        notes.append(f"Fewer than {minimum} trades, so not comparable: {', '.join(small) if len(small) <= MOST_GROUPS else f'{len(small)} of {len(groups)} groups'}.")
    if groups and (missing := len(view.closed) - sum(m["trade_count"].sample_size for _, m in groups)):
        notes.append(f"{counted(missing, 'closed trade')} without this information {'is' if missing == 1 else 'are'} left out.")
    if by in ("session", "peak_hour"):
        notes.append("A trade belongs to the time of its first entry.")
    return notes


def compares_fewer(groups: Groups) -> bool:
    """Some trades have slippage but no expected cost, so the slippage in the comparison is not that of all trades."""
    return any(c.trades < m["arrival_slippage_bps"].sample_size for _, m in groups for c in [cost_check(m)] if c)


def no_comparison(view: RunView) -> str:
    """Why the slippage of an analysis cannot be compared with what is normal. Empty when it can."""
    if view.metric("expected_cost_bps") is None:
        return "This run was calculated before the app knew expected costs. Run the analysis again to see them."
    if not view.run.parameters["order_cost_model"]:
        return ("Not available, because the order cost model was not installed when this run was calculated. README.md shows how to create it, under \"Train the order cost model\". "
                "Run the analysis again after that.")
    if cost_check(view.whole) is None:
        return ("Not available. It needs the order time, one-minute prices, and at least one closed trade with only market orders, limit orders that could be filled at once, or "
                "algorithmic orders in regular trading hours.")
    return ""


def not_evaluated(view: RunView) -> str:
    """The rules that nobody set a limit for."""
    return ", ".join(RULES.get(x.split(".")[1], x.split(".")[1].replace("_", " ")) for x in view.run.parameters["not_evaluated"])


def notices(view: RunView) -> list[str]:
    """What a reader of the results has to know, for example about missing prices."""
    found = []
    for w in view.run.warnings:
        text = w.split(": ", 1)[-1]
        for code, name in RULES.items():
            text = text.replace(code, name)
        found.append(text.replace("_", " "))
    return found


@dataclass(frozen=True, slots=True)
class PriceSeries:
    """Market prices that an analysis used: one symbol and one interval from one place."""
    provider: str
    dataset: str
    coverage: str
    interval: str
    symbol: str
    adjustment: str
    notes: str
    start: str                              # As text, a day for daily prices and otherwise with its time. Empty: unknown
    end: str


def price_series(view: RunView, zone: str) -> list[PriceSeries]:
    """Prices that came in several parts are one series."""
    parts: dict[tuple, list[tuple[str, str]]] = {}
    for r in view.sources:
        # Daily bars are stamped with midnight UTC of their trading day, so they get a date and no time
        start, end = ("" if x is None else str(x.astimezone(UTC).date()) if r.interval == "1d" else local_time(x, zone) for x in (r.returned_start, r.returned_end))
        key = (r.provider, r.dataset, r.coverage_label, r.interval, r.symbol, r.adjustment_mode, "; ".join(WARNING_TEXT.get(w, w) for w in r.warnings))
        parts.setdefault(key, []).append((start, end))
    return [PriceSeries(*key, min(start for start, _ in parts[key]), max(end for _, end in parts[key])) for key in sorted(parts)]


def settings_lines(parameters: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Every setting of an analysis with its name. Identifiers of stored prices are only counted, because nobody can read them."""
    lines: list[tuple[str, str]] = []

    def add(name: str, value: Any) -> None:
        if isinstance(value, Mapping) and value:
            for k, v in value.items():
                add(f"{name}, {sentence(k).lower()}" if name else sentence(k), v)
        elif isinstance(value, Sequence) and not isinstance(value, str) and value:
            lines.append((name, ", ".join(map(str, value))))
        else:
            lines.append((name, "Not set" if value is None or value == [] or value == {} else ("Yes" if value else "No") if isinstance(value, bool) else str(value)))
    for k, v in parameters.items():
        if k == "market_data":
            lines.append(("Market data", f"{len(v):,} series of prices"))
        elif k == "filters" and "trades" in v:
            add("Filters", {**v, "trades": f"{counted(len(v['trades']))} chosen in the blotter"})
        else:
            add("" if k == "config" else sentence(k), v)
    return lines


def curve_words(name: str, trades: int, highest: str, end) -> str:
    """The chart of the cumulative P&L for somebody who cannot see it."""
    return typeset(f"Cumulative {name[:1].lower()}{name[1:]} of {counted(trades, 'closed trade')}. {f'Highest point {highest}. ' if highest else ''}End {usd(end)}.")


def drawdown_words(trades: int, lowest: str) -> str:
    """The chart of the drawdown for somebody who cannot see it."""
    return typeset(f"Drawdown of {counted(trades, 'closed trade')}. " + (f"Lowest point {lowest}." if lowest else "The total never fell below an earlier highest point."))


def matching_text(trades: int, still_open: int) -> str:
    """How many trades a selection has, before its analysis is started."""
    if not trades:
        return "No trades match"
    found = f"{counted(trades)} match{'es' if trades == 1 else ''}"
    if not still_open:
        return found
    if still_open == trades:
        return f"{found}, but {'it is' if trades == 1 else 'all of them are'} still open"
    return f"{found}, {still_open:,} of them {'is' if still_open == 1 else 'are'} still open"
