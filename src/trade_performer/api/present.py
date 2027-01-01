"""Results of the use cases in the words of the screens. The words and formats come from `presenters`, which the other website reads as well."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from trade_performer.application.errors import AppError, DataUnavailable
from trade_performer.application.use_cases.blotter import BlotterRow, Record, explain_message, message_title
from trade_performer.application.use_cases.blotter_desk import BlotterView, OpenedTrade
from trade_performer.application.use_cases.import_fix import FixImportResult
from trade_performer.application.use_cases.import_trades import Preview
from trade_performer.application.use_cases.overview import SessionOverview
from trade_performer.application.use_cases.read_run import RunView
from trade_performer.application.use_cases.run_analysis import TradeAnalysis, TradeCheck
from trade_performer.domain.enums import (
    Direction,
    FixStatus,
    PnlBasis,
    RecordStatus,
    RunType,
    Severity,
    Side,
    SourceFormat,
)
from trade_performer.domain.models import Finding
from trade_performer.domain.services.trade_builder import open_position
from trade_performer.presenters import costs, imports, results, trades
from trade_performer.presenters.words import (
    MEANING,
    WARNING_TEXT,
    counted,
    duration,
    format_value,
    local_time,
    number_text,
    price_text,
    sentence,
    short_time,
    typeset,
    usd,
    value_text,
)

from . import schemas as out

SECONDS = "%Y-%m-%d %H:%M:%S"
# Of a FIX message, what a trader looks at. The other tags are technical, for example message numbers
MAIN_TAGS = {"35", "55", "54", "38", "40", "44", "99", "847", "848", "168", "126", "110", "111", "849", "32", "31", "60", "12", "17", "20001", "20002", "20003"}
VERDICTS = {"ABOVE_NORMAL": "above", "WITHIN_NORMAL": "normal", "BELOW_NORMAL": "below"}
SCORES = ("entry_timing_score", "exit_timing_score", "slippage_score", "efficiency_score")
MEASURES = ("arrival_slippage_bps", "price_improvement_bps", "planned_risk_reward")
LABELS = {name: label for label, name in trades.MEASURES} | {"slippage_score": "Slippage score"}
SLIPPAGE_SCORE = "100 at or below the expected cost, 50 at the edge of the normal range."


class Presenter:
    """`now` decides whether a date needs its year."""
    def __init__(self, zone: str, now: datetime):
        self._zone, self._now = zone, now

    # ---- parts
    def moment(self, value: datetime) -> out.Moment:
        return out.Moment(at=value, text=short_time(value, self._zone, self._now), full=local_time(value, self._zone, SECONDS))

    def _second(self, value: datetime | None) -> str:
        return local_time(value, self._zone, SECONDS)

    # ---- overview
    def overview(self, x: SessionOverview) -> out.OverviewAnswer:
        return out.OverviewAnswer(
            results=self._results(x.results, x.is_outdated) if x.results else None, next_step=x.next_step, tickets=x.tickets,
            imports=[out.ImportItem(id=i.import_id, file=i.file_name, format=i.source_format, status=imports.IMPORT_STATUS.get(i.status, i.status), is_stored=i.accepted_count > 0,
                                    accepted=i.accepted_count, rejected=i.rejected_count, duplicates=i.duplicate_count, imported=self.moment(i.created_at), is_demo=i.is_synthetic)
                     for i in x.files],
            runs=[out.RunSummary(id=r.run_id, started=self.moment(r.started_at), type=sentence(r.run_type), status=r.status.capitalize(), notices=len(r.warnings),
                                 is_analysis=r.run_type == RunType.TRADE_ANALYSIS.value) for r in x.runs])

    def _results(self, view: RunView, is_outdated: bool) -> out.SessionResults:
        net, closed, flagged = view.basis == PnlBasis.NET.value, [x for x in view.trades if x.status == "CLOSED"], results.flagged_trades(view)
        whole = {m.metric_name: m for m in view.metrics if m.group_by is None}
        groups = view.groups("strategy")
        chance = groups.pop(None, {}).get("group_difference_chance")
        ranked = sorted(((name, m) for name, m in groups.items() if m["trade_count"].sample_size), key=lambda x: -x[1]["total_pnl"].value)
        half = results.MOST_GROUPS // 2
        shown, notes = ranked if len(ranked) <= results.MOST_GROUPS else ranked[:half] + ranked[-half:], [results.chance_note(chance)]
        if len(shown) < len(ranked):
            notes.insert(0, f"These are the {half} best and the {half} worst of {len(ranked)} strategies.")
        if not ranked:
            notes = ["No closed trade has a strategy."]
        fees = whole["total_fees"].value
        return out.SessionResults(
            run_id=view.run.run_id, pnl_label=pnl_label(net), total=money(whole["total_pnl"].value), curve=self._curve(view, pnl_label(net), whole["total_pnl"].value),
            facts=[out.Choice(code=label, name=text) for label, text in (
                ("Closed trades", f"{len(closed):,}"), ("Period", results.period_text(x.exit_trade_date for x in closed)),
                ("Gross", money(whole["total_gross_pnl"].value).text), ("Fees", "Some are unknown" if fees is None else usd(fees)))],
            review=f"**{flagged:,} of {len(view.trades):,}** trades have findings." if flagged else results.NO_FINDINGS,
            findings=[out.FindingCount(name=value_text(k.code), level="review" if k.level == Severity.WARNING.value else "info", count=k.count, in_blotter=k.of_one_trade)
                      for k in results.finding_kinds(view)],
            figures=self._main_figures(whole, results.drawdown_note(view)),
            strategies=[out.GroupBar(name=value_text(name), pnl=money(m["total_pnl"].value), trades=counted(m["trade_count"].sample_size)) for name, m in shown],
            strategies_note=" ".join(x for x in notes if x), is_demo=view.is_synthetic, is_outdated=is_outdated)

    @staticmethod
    def _main_figures(m: Mapping, drawdown: str) -> list[out.Line]:
        def line(label: str, name: str, note: str, signed: bool = False) -> out.Line:
            x = m.get(name)
            known = x is not None and x.value is not None
            return out.Line(label=label, value=money(x.value) if signed and known else figure(x), note=note if known else "Data not available", meaning=MEANING[name], signed=signed)
        cost, payoff = costs.verdict(m.get("excess_slippage_bps")), m["payoff_ratio"]
        slippage_note = costs.VERDICT_TEXT[cost][1] if cost else f"Known for {counted(m['arrival_slippage_bps'].sample_size)}"
        return [line("Win rate", "win_rate", f"{m['win_count'].value:,.0f} of {counted(m['win_rate'].sample_size)}"),
                line("Average per trade", "expectancy_per_trade", f"Payoff ratio {format_value(payoff)}" if payoff.value is not None else "", signed=True),
                line("Largest drawdown", "max_drawdown", drawdown), line("Slippage", "arrival_slippage_bps", slippage_note),
                line("Efficiency", "efficiency_score", "Timing and slippage, 100 is best")]

    @staticmethod
    def _curve(view: RunView, label: str, end: Decimal) -> out.PnlCurve:
        """The result of each trade is stored in full cents, so their sum can miss the exact total by some cents. The curve ends at the exact one."""
        data = [(x, total) for x, total, _ in view.series()]
        data[-1] = data[-1][0], end
        ends = {x.exit_trade_date: i for i, (x, _) in enumerate(data)}                  # The last trade of each day
        best = max(range(len(data)), key=lambda i: data[i][1])
        top = f"{usd(data[best][1])} on {results.day_text(data[best][0].exit_trade_date)}" if data[best][1] > 0 else ""
        return out.PnlCurve(
            totals=[float(total) for _, total in data],
            days=[out.CurveDay(day=day, text=typeset(f"{results.day_text(day)}, {usd(data[i][1])}"), trades=i + 1) for day, i in ends.items()],
            highest=out.HighestPoint(trade=best + 1, text=top) if top else None, words=results.curve_words(label, len(data), top, end))

    # ---- blotter
    def blotter(self, view: BlotterView) -> out.BlotterAnswer:
        rows = [self.row(r, view.checks.get(r.key), view.net) for r in view.rows]
        return out.BlotterAnswer(pnl_label=pnl_label(view.net), rows=rows, has_demo=any(r.is_demo for r in rows), problem=problem(view.problem))

    def row(self, r: BlotterRow, check: TradeCheck | None, net: bool) -> out.TradeRow:
        x, first = r.trade, r.fills[0].execution
        pnl, last = None if x is None else x.net_pnl if net else x.gross_pnl, x.exit_at if x else first.executed_at
        leaving = first.price if x is None else x.avg_exit if x.exit_at else None
        return out.TradeRow(
            key=r.key, symbol=first.symbol, side=value_text(x.direction.value) if x else "Sell", status=trades.STATUS[r.status], quantity=count(x.quantity if x else r.fills[0].quantity),
            opened=self.moment(x.entry_at) if x else None, closed=self.moment(last) if last else None, entry=price(x.avg_entry) if x else None, exit=price(leaving),
            pnl=None if pnl is None else money(pnl), findings=names(check.findings) if check else [],
            check="not-checked" if check is None else "checked" if check.has_prices else "prices-missing", execution=trades.worked_by(r), execution_filter=trades.execution_names(r),
            sources=list(r.sources), broker=first.broker, strategy=first.strategy_id, is_demo=any(i.is_synthetic for i in r.imports))

    # ---- one trade
    def trade(self, x: OpenedTrade) -> out.TradeAnswer:
        r, first = x.row, x.row.fills[0].execution
        return out.TradeAnswer(
            row=self.row(r, x.check, x.net), pnl_label=pnl_label(x.net), headline=self._headline(r), check=self._check(x.check) if x.check else None,
            advice=None if r.trade else trades.unmatched_advice(r), analysis=self._analysis(x.analysis) if x.analysis else None, problem=problem(x.problem),
            fills=[out.FillLine(time=self._second(e.executed_at), side=trades.side_text(e.side), quantity=number_text(f.quantity), price=price_text(e.price), fees=usd(f.fees),
                                limit_price=price_text(e.limit_price), order_time=self._second(e.order_time) or "Not recorded", exec_id=e.exec_id or "Not recorded")
                   for f in r.fills for e in [f.execution]],
            details=[out.Choice(code=label, name=text) for label, text in (
                ("Broker", first.broker or "Not recorded"), ("Strategy", first.strategy_id or "Not recorded"), ("Execution", ", ".join(trades.worked_by(r))),
                ("Source", ", ".join(r.sources)))],
            algorithms=[out.AlgorithmLines(title=f"{trades.side_text(side)} order: {a.name}", settings=[
                out.Choice(code=label, name=self._second(value) if isinstance(value, datetime) else value) for label, value in a.settings])
                for side, a in dict.fromkeys((f.execution.side, a) for f, a in zip(r.fills, r.algorithms) if a)],
            records_label="FIX messages" if any(i.source_format == SourceFormat.FIX.value for i in r.imports) else "File rows",
            tickets=[out.TicketItem(id=i.import_id, entered=self._second(i.created_at)) for i in r.tickets], closing=closing(r))

    def _headline(self, r: BlotterRow) -> str:
        x = r.trade
        if x is None:
            return f"Sold {self.moment(r.fills[0].execution.executed_at).text}"
        start = self.moment(x.entry_at).text
        if not x.exit_at:
            return f"Open since {start}"
        end, same = self.moment(x.exit_at).text, local_time(x.entry_at, self._zone, "%Y-%m-%d") == local_time(x.exit_at, self._zone, "%Y-%m-%d")
        return f"{start} to {end.rsplit(' ', 1)[-1] if same else end}, held {duration(x.holding_minutes)}"

    def _check(self, c: TradeCheck) -> out.CheckAnswer:
        return out.CheckAnswer(
            points=[*map(finding, c.findings), *(out.Point(title=one.rule, text=typeset(one.text), level="ok") for one in c.checks if one.done and not one.findings)],
            nothing_found=None if c.findings else trades.nothing_found(c), skipped=[out.Point(title=one.rule, text=typeset(one.text), level="skipped") for one in c.checks if not one.done],
            together=[finding(f) for f in c.patterns],
            again=f"The prices are looked up again after {local_time(c.again_at, self._zone, '%H:%M')}, New York time." if not c.has_prices and c.again_at else None)

    def _analysis(self, r: TradeAnalysis) -> out.AnalysisAnswer:
        x, charts, c, expected = r.trade, trades.day_charts(r, self._zone), costs.cost_check(r.metrics), r.metrics.get("expected_cost_bps")
        known = expected is not None and expected.value is not None
        result = [out.Line(label="Average entry price", value=price(x.avg_entry))]
        if x.exit_at:
            result += [out.Line(label="Average exit price", value=price(x.avg_exit)), out.Line(label="Gross P&L", value=money(x.gross_pnl), signed=True)]
        else:
            still = open_position(x)
            result += [out.Line(label="Open quantity", value=count(still.open_quantity)),
                       out.Line(label="Realised P&L, gross", value=money(still.realized_gross), signed=True, meaning="From the part of the position that is already closed")]
        result.append(out.Line(label="Fees", value=fee(x.fees), note="" if x.fees is not None else trades.NO_FEES))
        if x.exit_at:
            result.append(out.Line(label="Net P&L", value=money(x.net_pnl), signed=True))
        measures = [metric(r.metrics, name) for name in MEASURES]
        if known and c is None:                                     # Without slippage there is nothing to compare, but the usual cost is known
            measures.append(out.Line(label="Expected cost", value=figure(expected), note="; ".join(r.metrics["arrival_slippage_bps"].warnings), meaning=MEANING["expected_cost_bps"]))
        from_stock = [costs.calculated_from(r.stock)] if r.stock and known else []
        return out.AnalysisAnswer(
            charts=[out.ChartDay(day=d.day, points=[out.ChartPoint(minute=p.minute, time=p.time, close=p.close, high=p.high, low=p.low) for p in d.points],
                                 fills=[out.ChartFill(minute=f.minute, time=f.time, price=f.price, price_text=price_text(Decimal(str(f.price))), quantity=number_text(Decimal(str(f.quantity))),
                                                      side=f.side, label=f.label) for f in d.fills]) for d in charts],
            chart_note=trades.chart_note(r, bool(charts)), result=result, slippage=slippage(c, from_stock) if c else None,
            slippage_note="" if c else (expected.warnings[0] if expected and expected.warnings else trades.NO_EXPECTED_COST) if not known else " ".join(from_stock),
            scores=[metric(r.metrics, name) for name in SCORES], measures=measures, timing_note=trades.TIMING_NOTE,
            market=[out.Line(label="Trend on the entry day", value=out.Figure(value=None, text=value_text(r.regime.label.value if r.regime else "UNAVAILABLE")),
                             note=typeset(r.regime.reason or "") if r.regime else ""),
                    out.Line(label="Time of day", value=out.Figure(value=None, text=value_text(x.entry_bucket.value if x.entry_bucket else "UNAVAILABLE")))],
            warnings=[typeset(w.split(": ", 1)[-1]) for w in r.warnings])

    # ---- original data and tickets
    def record(self, x: Record) -> out.RecordAnswer:
        return out.RecordAnswer(title=x.title, time=local_time(x.at, self._zone, "%H:%M:%S"), fields=[field(f) for f in x.fields])

    def messages(self, raw: Iterable[str]) -> list[out.RecordAnswer]:
        """Of a ticket. The title says which order the message belongs to when there are two."""
        raw = list(raw)
        several = len({next((f["Value"] for f in explain_message(x) if f["Tag"] == "11"), "") for x in raw}) > 1
        found = []
        for x in raw:
            fields = explain_message(x)
            title, order = message_title(x).split(":")[0], next((f["Value"] for f in fields if f["Tag"] == "11"), "")
            found.append(out.RecordAnswer(title=f"{title}, {'closing' if order.endswith('-2') else 'opening'}" if several else title, time="", fields=[field(f) for f in fields]))
        return found

    # ---- import
    def file_check(self, p: Preview) -> out.FileCheck:
        good = [e for r in p.rows if r.status is RecordStatus.ACCEPTED for e in r.executions]
        return out.FileCheck(
            accepted=p.count(RecordStatus.ACCEPTED), rejected=p.count(RecordStatus.REJECTED), duplicates=p.count(RecordStatus.DUPLICATE),
            candidates=[r.position for r in p.rows if r.status is RecordStatus.CANDIDATE],
            first_rows=[out.AcceptedRow(time=self._second(e.executed_at), symbol=e.symbol, side=trades.side_text(e.side), quantity=count(e.quantity), price=price(e.price),
                                        fees=fee(e.fees), session=value_text(e.market_session.value if e.market_session else "UNAVAILABLE"), broker=e.broker or "Not recorded",
                                        strategy=e.strategy_id or "Not recorded") for e in good[:20]],
            rejected_rows=[out.RejectedRow(row=r.position, field=e.field, value=e.original, reason=e.reason, code=e.code, title=imports.rejected_title(e), text=imports.rejected_text(e))
                           for r in p.rows for e in r.errors],
            fees_missing=any(e.fees is None for e in good), is_repeat=p.repeat_of is not None)

    def new_findings(self, view: BlotterView, import_id: UUID) -> out.NewFindings:
        new = view.of_import(import_id)
        return out.NewFindings(
            summary=imports.new_trades_text(new) if new else "", missing_prices=imports.missing_prices_text(new), problem=problem(view.problem),
            findings=[out.NewFinding(key=r.key, symbol=first.symbol, opened=self.moment(first.executed_at), name=x.title, level=x.level, text=x.text)
                      for r, c in new for first in [r.fills[0].execution] for x in map(finding, c.findings)])

    def fix_check(self, r: FixImportResult) -> out.FixCheck:
        counts, notes = r.status_counts, defaultdict(list)
        for number, _, text in r.warnings:
            notes[number].append(text)
        return out.FixCheck(
            summary=imports.log_summary(r), messages=len(r.messages), valid=counts[FixStatus.VALID], rejected=imports.rejected_messages(r),
            repeats=sum(counts[x] for x in imports.SENT_TWICE), is_repeat=r.repeat_of is not None,
            not_used=[out.Point(title=title, text=text, level="info" if status in imports.SENT_TWICE or status is FixStatus.UNSUPPORTED_TYPE else "review")
                      for status, title, text in imports.not_used(r)],
            orders=[out.FixOrderLine(order=o.root_cl_ord_id or "", symbol=o.symbol or "", side=trades.side_text(o.side) if o.side else "", status=sentence(o.status.value),
                                     ordered=count(o.order_qty) if o.order_qty else NOT_GIVEN, filled=count(o.cum_qty), average_price=price(o.avg_price) if o.avg_price else NOT_GIVEN,
                                     fills=len(o.active), sent=self._second(o.order_time), notes="; ".join(o.warnings)) for o in r.orders],
            lines=[out.FixMessageLine(number=m.sequence_no, type=m.msg_type or "", result=sentence(m.status.value), reason="; ".join([*filter(None, [m.reason]), *notes[m.sequence_no]]),
                                      order=m.get(11) or "") for m in r.messages],
            warnings=[f"Message {number}: {text}" for number, _, text in r.warnings])


# ---- figures
NOT_GIVEN = out.Figure(value=None, text="N/A")


def number(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def money(value: Decimal | None) -> out.Figure:
    return out.Figure(value=number(value), text=typeset(usd(value, signed=True)))


def fee(value: Decimal | None) -> out.Figure:
    return out.Figure(value=number(value), text=usd(value))


def price(value: Decimal | None) -> out.Figure | None:
    return None if value is None else out.Figure(value=float(value), text=price_text(value))


def count(value: Decimal) -> out.Figure:
    return out.Figure(value=float(value), text=number_text(value))


def figure(m) -> out.Figure:
    return out.Figure(value=None if m is None else number(m.value), text=typeset(format_value(m)))


def metric(metrics: Mapping, name: str) -> out.Line:
    m = metrics.get(name)
    notes = "; ".join(WARNING_TEXT.get(w, w) for w in m.warnings) if m else ""
    return out.Line(label=LABELS[name], value=figure(m), note=notes[:1].upper() + notes[1:], meaning=MEANING.get(name, SLIPPAGE_SCORE))


def pnl_label(net: bool) -> str:
    return "Net P&L" if net else "Gross P&L"


# ---- words
def names(findings: Iterable[Finding]) -> list[out.FindingName]:
    """Each name once, those to review first, which is the order in which they come."""
    found = {}
    for f in findings:
        found.setdefault(value_text(f.finding_type.value), level(f))
    return [out.FindingName(name=name, level=how) for name, how in found.items()]


def level(f: Finding) -> str:
    return "review" if f.severity is Severity.WARNING else "info"


def finding(f: Finding) -> out.Point:
    return out.Point(title=value_text(f.finding_type.value), text=typeset(f.message), level=level(f))


def slippage(c: costs.CostCheck, more: list[str]) -> out.SlippageAnswer:
    def bps(value: float) -> out.Figure:
        return out.Figure(value=round(value, 4), text=typeset(f"{costs.bps(value)} bps"))
    return out.SlippageAnswer(verdict=VERDICTS[c.verdict], label=costs.VERDICT_TEXT[c.verdict][0], text=typeset(costs.compared(c, "The fills of this trade")).replace("**-", "**\u2212"),
                              slippage=bps(c.slippage), expected=bps(c.expected), low=bps(c.low), high=bps(c.high), notes=[typeset(costs.basis_text(c)), *more])


def closing(r: BlotterRow) -> out.ClosingTicket | None:
    if r.trade is None or r.trade.exit_at:
        return None
    x = r.trade
    return out.ClosingTicket(symbol=x.symbol, side=Side.SELL if x.direction is Direction.LONG else Side.BUY, quantity=f"{open_position(x).open_quantity.normalize():f}",
                             broker=x.broker or "", strategy=x.strategy_id or "")


def field(x: Mapping[str, str]) -> out.RecordField:
    """A tag of a FIX message, or a column of a file row, which has neither a number nor a meaning."""
    tag = x.get("Tag", "")
    return out.RecordField(tag=tag, name=x.get("Name", x.get("Column", "")), value=x["Value"], meaning=x.get("Meaning", ""), main=not tag or tag in MAIN_TAGS)


def problem(exc: AppError | None) -> out.Problem | None:
    return None if exc is None else out.Problem(code=exc.code, message=exc.message, reasons=list(exc.reasons) if isinstance(exc, DataUnavailable) else [])
