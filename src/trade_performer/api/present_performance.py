"""One analysis in the words of its page. The parts that other pages have as well come from `present`."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from uuid import UUID

from trade_performer.application.ports.runs import StoredFinding, StoredTrade
from trade_performer.application.use_cases.performance import Choices, OpenedAnalysis
from trade_performer.application.use_cases.read_run import RunView
from trade_performer.domain.enums import MarketSession, PnlBasis, Severity, TradeStatus
from trade_performer.domain.models import Trade
from trade_performer.presenters import costs, results, trades
from trade_performer.presenters.words import (
    MEANING,
    counted,
    explain,
    format_value,
    typeset,
    usd,
    value_text,
)

from . import schemas as out
from .present import (
    NOT_GIVEN,
    SLIPPAGE_SCORE,
    VERDICTS,
    Presenter,
    bps,
    cost_range,
    count,
    figure,
    money,
    number,
    pnl_label,
    price,
    slippage,
)

QUALITY = {"efficiency_score": "Efficiency", "slippage_score": "Slippage score", "entry_timing_score": "Entry timing", "exit_timing_score": "Exit timing",
           "regime_alignment_rate": "With the market trend"}
INTERVALS = {"1d": "Daily prices", "1m": "One-minute prices"}
FEW_TRADES = "There are few trades, so these figures may change with more data."
MOST_NAMES = 3                                                      # As many symbols are named in one row


def performance_of(x: OpenedAnalysis, words: Presenter) -> out.PerformanceAnswer:
    view, net, whole = x.view, x.view.basis == PnlBasis.NET.value, x.view.whole
    closed, checked = view.closed, costs.cost_check(whole)
    series = results.price_series(view, words.zone)
    return out.PerformanceAnswer(
        run_id=view.run.run_id, pnl_label=pnl_label(net), is_demo=view.is_synthetic, is_outdated=x.is_outdated,
        facts=[counted(len(closed), "closed trade"), results.period_text(t.exit_trade_date for t in closed), "Net of fees" if net else "Gross, some fees are unknown", "New York time"]
        if closed else [],
        few_trades=FEW_TRADES if closed and "LOW_SAMPLE" in whole["total_pnl"].warnings else "",
        results=_main_figures(view, net) if closed else [],
        quality=[_line(whole, name, label) for name, label in QUALITY.items()] if closed else [], quality_note=f"Scores run from 0 to 100. {trades.TIMING_NOTE}",
        arrival=_line(whole, "arrival_slippage_bps", "Arrival slippage of all trades"), slippage_note=results.no_comparison(view),
        slippage=slippage(checked, "Your fills", [f"Covers {checked.trades:,} of {counted(len(closed), 'closed trade')}.", typeset(costs.basis_text(checked))], in_sentence=True)
        if checked else None,
        curve=words.curve(view, pnl_label(net), whole["total_pnl"].value) if closed else None, drawdown=_drawdown(view) if closed else None,
        breakdowns=[_breakdown(view, code) for code in results.BREAKDOWNS], findings=_findings(view, words), nothing_found=results.NO_FINDINGS,
        not_checked=results.not_evaluated(view), trades=[_trade(t, view, net, words) for t in reversed(view.trades)], prices=_price_groups(series),
        series=[out.PriceSeriesLine(symbol=p.symbol, prices=INTERVALS.get(p.interval, p.interval), start=p.start, end=p.end, provider=p.provider, adjustment=p.adjustment,
                                    dataset=p.dataset, coverage=p.coverage, notes=p.notes) for p in series],
        notices=[typeset(n) for n in results.notices(view)], method=costs.method(checked.basis) if checked else [], version=view.run.formula_version,
        settings=[out.Choice(code=name, name=value) for name, value in results.settings_lines(view.run.parameters)])


# ---- the figures at the top
def _line(metrics: Mapping, name: str, label: str, signed: bool = False, note: str = "") -> out.Line:
    """The help text says what the figure means, from how many trades it comes, and what limits it."""
    m = metrics.get(name)
    known = m is not None and m.value is not None
    return out.Line(label=label, value=money(m.value) if signed and known else figure(m), signed=signed, note=note if known else "Data not available",
                    meaning=typeset(f"{MEANING.get(name, SLIPPAGE_SCORE)} {explain(m)}."))


def _main_figures(view: RunView, net: bool) -> list[out.Line]:
    whole, share = view.whole, view.metric("max_drawdown_pct")
    fall = f"{format_value(share)} of the equity at the peak before it" if share and share.value is not None else results.drawdown_note(view)
    return [_line(whole, "total_pnl", pnl_label(net), signed=True), _line(whole, "win_rate", "Win rate"), _line(whole, "expectancy_per_trade", "Average per trade", signed=True),
            _line(whole, "payoff_ratio", "Payoff ratio"), _line(whole, "max_drawdown", "Largest drawdown", note=fall)]


def _drawdown(view: RunView) -> out.PnlCurve:
    """The result of each trade is stored in full cents, so the lowest point can miss the exact one by some cents. The exact one is shown."""
    data, worst = [(x, fall) for x, _, fall in view.series()], view.metric("max_drawdown").value
    lowest = min(range(len(data)), key=lambda i: data[i][1])
    if worst:
        data[lowest] = data[lowest][0], -worst
    days = {x.exit_trade_date: i for i, (x, _) in enumerate(data)}                      # The last trade of each day
    text = typeset(f"{usd(-worst)} on {results.day_text(data[lowest][0].exit_trade_date)}") if worst else ""
    return out.PnlCurve(totals=[float(fall) for _, fall in data], mark=out.MarkedPoint(trade=lowest + 1, text=text) if text else None,
                        days=[out.CurveDay(day=day, text=typeset(f"{results.day_text(day)}, {usd(data[i][1])}"), trades=i + 1) for day, i in days.items()],
                        words=results.drawdown_words(len(data), text))


# ---- breakdowns
def _breakdown(view: RunView, by: str) -> out.Breakdown:
    groups, chance = results.breakdown(view, by)
    if by == "session":                                 # The times of a day have an order of their own
        order = list(MarketSession)
        groups.sort(key=lambda x: order.index(MarketSession(x[0])))
    notes, said = results.breakdown_notes(view, by, groups), results.chance_text(chance)
    if results.compares_fewer(groups):
        notes.append(costs.SOME_COMPARED)
    return out.Breakdown(code=by, name=results.BREAKDOWNS[by], groups=[_group(name, m) for name, m in groups], notes=notes,
                         chance=out.ChanceNote(title=said[0], text=said[1], may_be_chance=chance.value >= results.CHANCE_LIMIT) if said else None)


def _group(name: str, m: Mapping) -> out.GroupLine:
    c, excess = costs.cost_check(m), m.get("excess_slippage_bps")
    above = NOT_GIVEN if excess is None or excess.value is None else out.Figure(value=number(excess.value), text=typeset(f"{excess.value:+.2f} bps"))
    return out.GroupLine(name=value_text(name), trades=m["trade_count"].sample_size, win_rate=figure(m["win_rate"]), average=money(m["expectancy_per_trade"].value),
                         pnl=money(m["total_pnl"].value), slippage=figure(m.get("arrival_slippage_bps")), excess=above, efficiency=figure(m.get("efficiency_score")),
                         cost=out.CostRange(**cost_range(c), label=costs.VERDICT_TEXT[c.verdict][0]) if c else None)


# ---- findings and trades
def _findings(view: RunView, words: Presenter) -> list[out.FindingLine]:
    """The latest first, and of the same moment those to review."""
    known = {x.trade_id: x for x in view.trades}
    lines = [_finding(f, [known[i] for i in map(UUID, f.evidence.get("trade_ids", ())) if i in known], view, words) for f in view.findings]
    return sorted(lines, key=lambda x: x.opened.at, reverse=True)


def _finding(f: StoredFinding, about: Sequence[StoredTrade], view: RunView, words: Presenter) -> out.FindingLine:
    one = about[0] if f.trade_id and about else None
    times = sorted(x.entry_at for x in about) or [view.run.started_at]
    opened = words.moment(times[-1])
    if one is None:
        first, last = (words.moment(t).text.rsplit(" ", 1)[0] for t in (times[0], times[-1]))
        opened = out.Moment(at=opened.at, text=first if first == last else f"{first} to {last}", full=f"{words.moment(times[0]).full} to {opened.full}")
    return out.FindingLine(key=_key(view, one), trade=one.symbol if one else counted(len(about)) if about else "Several trades", about=_about(one) if one else "", opened=opened,
                           name=value_text(f.finding_type), level="review" if f.severity == Severity.WARNING.value else "info", text=typeset(f.message), strategy=f.strategy_id)


def _about(x: StoredTrade) -> str:
    return f"{value_text(x.direction)} {count(x.quantity).text}"


def _key(view: RunView, x: StoredTrade | None) -> str | None:
    """The blotter finds a trade by the fill that opened it. The fills of a deleted ticket are gone."""
    return str(view.openings[x.trade_id]) if x and x.trade_id in view.openings else None


def _trade(x: StoredTrade, view: RunView, net: bool, words: Presenter) -> out.AnalysedTrade:
    m = view.trade_metrics.get(x.trade_id, {})
    pnl, verdict = x.net_pnl if net else x.gross_pnl, costs.verdict(m.get("excess_slippage_bps"))
    slip, expected = (bps(k.value) if (k := m.get(name)) else NOT_GIVEN for name in ("arrival_slippage_bps", "expected_cost_bps"))
    return out.AnalysedTrade(
        key=_key(view, x), symbol=x.symbol, side=value_text(x.direction), status=trades.STATUS[x.status], quantity=count(x.quantity), opened=words.moment(x.entry_at),
        closed=words.moment(x.exit_at) if x.exit_at else None, entry=price(x.avg_entry), exit=price(x.avg_exit), pnl=None if pnl is None else money(pnl), slippage=slip,
        expected=expected, verdict=VERDICTS.get(verdict), verdict_text=costs.VERDICT_TEXT[verdict][0] if verdict else "Not available", efficiency=figure(m.get("efficiency_score")),
        trend=value_text(view.regimes[x.regime_id].label if x.regime_id in view.regimes else "UNAVAILABLE"), strategy=x.strategy_id, broker=x.broker)


# ---- data and method
def _price_groups(series: Sequence[results.PriceSeries]) -> list[out.PriceGroup]:
    """One line for the prices of all symbols that came from the same place and have the same notes."""
    found: dict[tuple, list[results.PriceSeries]] = defaultdict(list)
    for p in series:
        found[p.interval, p.provider, p.coverage, p.notes].append(p)
    lines = []
    for (interval, provider, coverage, notes), same in found.items():
        symbols, days = sorted({p.symbol for p in same}), [date.fromisoformat(text[:10]) for p in same for text in (p.start, p.end) if text]
        lines.append(out.PriceGroup(prices=INTERVALS.get(interval, interval), symbols=", ".join(symbols) if len(symbols) <= MOST_NAMES else f"{len(symbols)} symbols",
                                    period=results.period_text(days) if days else "Not known", provider=provider, coverage=". ".join(x[:1].upper() + x[1:] for x in (coverage, notes) if x)))
    return lines


# ---- a new analysis
def choices_of(x: Choices) -> out.AnalysisChoices:
    return out.AnalysisChoices(files=[out.SourceItem(id=i.import_id, file=i.file_name, accepted=i.accepted_count) for i in x.files], tickets=x.tickets, symbols=x.symbols,
                               strategies=x.strategies, brokers=x.brokers, first_day=x.first_day, last_day=x.last_day)


def match_of(found: Sequence[Trade]) -> out.AnalysisMatch:
    closed = sum(x.status is TradeStatus.CLOSED for x in found)
    return out.AnalysisMatch(trades=len(found), closed=closed, text=results.matching_text(len(found), len(found) - closed))
