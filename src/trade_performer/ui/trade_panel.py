"""The side panel of the blotter: the analysis of one trade, its fills, and the original data."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from uuid import UUID

import pandas as pd
import streamlit as st

from trade_performer.application.use_cases.blotter import UNMATCHED, BlotterRow
from trade_performer.application.use_cases.run_analysis import TradeAnalysis, TradeCheck
from trade_performer.bootstrap import App
from trade_performer.domain.enums import Severity, SourceFormat
from trade_performer.domain.services.trade_builder import open_position
from trade_performer.presenters.trades import (
    MEASURES,
    NO_EXPECTED_COST,
    NO_FEES,
    STATUS,
    TIMING_NOTE,
    chart_note,
    day_charts,
    nothing_found,
    side_text,
    unmatched_advice,
    worked_by,
)

from .charts import price_path
from .common import (
    MEANING,
    WARNING_TEXT,
    duration,
    format_value,
    get_app,
    local_time,
    number_text,
    price_text,
    show_errors,
    usd,
    value_text,
)
from .costs import basis_text, calculated_from, cost_check, cost_summary
from .ticket import tag_table

__all__ = ["trade_panel", "worked_by"]


def trade_panel(app: App, session_id: UUID, row: BlotterRow, check: TradeCheck | None, net: bool, close: Callable[[], None], close_position: Callable[[], None]) -> None:
    """`net` says how the table shows results. The panel starts with the same figure and then lists gross, fees, and net."""
    x, first = row.trade, row.fills[0].execution
    with st.container(border=True):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            quantity = number_text(x.quantity if x else row.fills[0].quantity)
            st.subheader(f"{first.symbol} · {value_text(x.direction.value) if x else 'Sell'} · {quantity}", anchor=False, width="content")
            st.button("Close", icon=":material/close:", type="tertiary", on_click=close, key="close_panel")
        with st.container(horizontal=True, gap="small"):
            st.badge(STATUS[row.status], color="orange" if row.status == UNMATCHED else "gray")
            for name in worked_by(row):
                if name != value_text("UNKNOWN"):
                    st.badge(name, color="gray")
            if any(i.is_synthetic for i in row.imports):
                st.badge("Demo data", icon=":material/science:", color="orange")
        is_fix = any(i.source_format == SourceFormat.FIX.value for i in row.imports)
        analysis, fills, original = st.tabs(["Analysis", "Fills", "FIX messages" if is_fix else "File rows"], key="panel_tabs")
        with analysis, show_errors():
            if x is None:
                _findings(check)
                st.info(unmatched_advice(row))
            else:
                _analysis(_calculated(app, row, check), check, net, close_position)
        with fills:
            _fills(row)
        with original, show_errors():
            _original(app, session_id, row)
        if row.tickets:
            _delete(app, session_id, row, close)


def _calculated(app: App, row: BlotterRow, check: TradeCheck | None) -> TradeAnalysis:
    """Kept until another trade is opened, or this one gets another fill or is checked again, so that the figures and the findings use the same prices."""
    wanted = [(f.execution.execution_id, f.quantity) for f in row.fills], check and check.at
    saved = st.session_state.get("blotter_analysis")
    if not saved or saved[0] != wanted:
        with st.spinner("Calculating…"):
            saved = st.session_state.blotter_analysis = wanted, app.run_analysis.one_trade(row.trade)
    return saved[1]


def _section(title: str):
    st.markdown(f"##### {title}")
    return st.container(gap="xsmall")


def _line(label: str, value: str, note: str = "", meaning: str | None = None) -> None:
    with st.container(horizontal=True, horizontal_alignment="distribute", gap="small"):
        st.markdown(label, help=meaning, width="content")
        st.markdown(f"**{value}**".replace("$", r"\$"), width="content")
    if note:
        st.caption(note)


def _point(icon: str, title: str, text: str) -> None:
    st.markdown(f"{icon} **{title}**  \n{text}".replace("$", r"\$"))


def _findings(c: TradeCheck | None) -> None:
    """What was found, then what is in order, then what could not be checked and why. So a trade without findings is not taken for one that nobody looked at."""
    with _section("Findings"):
        if c is None:
            st.write("This trade could not be checked.")
            return
        for f in c.findings:
            _point(":orange[:material/flag:]" if f.severity is Severity.WARNING else ":blue[:material/info:]", value_text(f.finding_type.value), f.message)
        if not c.findings:
            st.write(nothing_found(c))
        for one in c.checks:
            if one.done and not one.findings:
                _point(":green[:material/check:]", one.rule, one.text)
        if skipped := [one for one in c.checks if not one.done]:
            st.caption("Not checked  \n" + "  \n".join(f"**{one.rule}**: {one.text}" for one in skipped))
        if not c.has_prices and c.again_at:
            st.caption(f"The prices are looked up again after {local_time(c.again_at, '%H:%M')}, New York time.")
    if c.patterns:
        with _section("Together with other trades"):
            for f in c.patterns:
                _point(":orange[:material/flag:]" if f.severity is Severity.WARNING else ":blue[:material/info:]", value_text(f.finding_type.value), f.message)


def _analysis(r: TradeAnalysis, check: TradeCheck | None, net: bool, close_position: Callable[[], None]) -> None:
    x, left, right = r.trade, *st.columns(2)
    if x.exit_at:
        left.metric("Net P&L" if net else "Gross P&L", usd(x.net_pnl if net else x.gross_pnl, signed=True))
        right.metric("Holding time", duration(x.holding_minutes))
    else:
        still = open_position(x)
        left.metric("Open quantity", number_text(still.open_quantity))
        right.metric("Realised P&L, gross", usd(still.realized_gross, signed=True), help="From the part of the position that is already closed")
        if st.button("Close this position", icon=":material/task_alt:", help="Opens a ticket with the same symbol, broker, and strategy"):
            close_position()
    _findings(check)
    _charts(r)
    with _section("Result"):
        _line("Average entry price", price_text(x.avg_entry))
        if x.exit_at:
            _line("Average exit price", price_text(x.avg_exit))
            _line("Gross P&L", usd(x.gross_pnl, signed=True))
        _line("Fees", usd(x.fees), "" if x.fees is not None else NO_FEES)
        if x.exit_at:
            _line("Net P&L", usd(x.net_pnl, signed=True))
    with _section("Slippage and the normal range"):
        _costs(r)
    with _section("Execution quality"):
        for label, name in MEASURES:
            m = r.metrics[name]
            notes = "; ".join(WARNING_TEXT.get(w, w) for w in m.warnings)
            _line(label, format_value(m), notes[:1].upper() + notes[1:], MEANING[name])
        st.caption(TIMING_NOTE)
    with _section("Market"):
        _line("Trend on the entry day", value_text(r.regime.label.value if r.regime else "UNAVAILABLE"), r.regime.reason if r.regime else "")
        _line("Time of day", value_text(x.entry_bucket.value))
    for w in r.warnings:
        st.caption(w.split(": ", 1)[-1])


def _costs(r: TradeAnalysis) -> None:
    """Is the slippage of this trade normal for its orders? Without slippage, at least the expected cost is shown, or the reason why there is none."""
    c, m = cost_check(r.metrics), r.metrics.get("expected_cost_bps")
    if c:
        cost_summary(c, "The fills of this trade")
        st.caption(basis_text(c))
    elif m is None or m.value is None:
        st.caption(m.warnings[0] if m and m.warnings else NO_EXPECTED_COST)
    else:
        _line("Expected cost", format_value(m), "; ".join(r.metrics["arrival_slippage_bps"].warnings), MEANING["expected_cost_bps"])
    if r.stock and m and m.value is not None:
        st.caption(calculated_from(r.stock).replace("$", r"\$"))


def _charts(r: TradeAnalysis) -> None:
    drawn = day_charts(r, get_app().settings.app_timezone)
    for x in drawn:
        st.markdown(f"##### Price on {x.day}")
        st.altair_chart(price_path(pd.DataFrame([asdict(p) for p in x.points]), pd.DataFrame([asdict(f) for f in x.fills])), theme=None)
    if note := chart_note(r, bool(drawn)):
        st.caption(note)


def _fills(row: BlotterRow) -> None:
    money = st.column_config.NumberColumn(format="dollar")
    st.dataframe([{"Time": local_time(e.executed_at, "%Y-%m-%d %H:%M:%S"), "Side": side_text(e.side), "Quantity": float(f.quantity), "Price": float(e.price),
                   "Fees": None if f.fees is None else float(f.fees), "Limit price": None if e.limit_price is None else float(e.limit_price),
                   "Order time": local_time(e.order_time, "%Y-%m-%d %H:%M:%S") or None, "Execution ID": e.exec_id} for f in row.fills for e in [f.execution]],
                 hide_index=True, placeholder="N/A", column_config={"Price": money, "Fees": money, "Limit price": money, "Quantity": st.column_config.NumberColumn(format="localized")})
    first = row.fills[0].execution
    _line("Broker", first.broker or "Not recorded")
    _line("Strategy", first.strategy_id or "Not recorded")
    _line("Source", ", ".join(row.sources))
    for side, algorithm in dict.fromkeys((f.execution.side, a) for f, a in zip(row.fills, row.algorithms) if a):
        with _section(f"{side_text(side)} order: {algorithm.name}"):
            for label, value in algorithm.settings:
                _line(label, local_time(value, "%Y-%m-%d %H:%M:%S") if isinstance(value, datetime) else value)
            if not algorithm.settings:
                st.caption("No settings were recorded.")


def _original(app: App, session_id: UUID, row: BlotterRow) -> None:
    records = app.blotter.records(session_id, row)
    if not records:
        st.info("The original data is not available.")
        return
    number = st.selectbox("Record", range(len(records)), key=f"record_{row.key}",
                          format_func=lambda i: f"{i + 1}. {records[i].title}" + (f", {local_time(records[i].at, '%H:%M:%S')}" if records[i].at else ""))
    tag_table(records[number].fields)


def _delete(app: App, session_id: UUID, row: BlotterRow, close: Callable[[], None]) -> None:
    with st.popover("Delete ticket", icon=":material/delete:", type="tertiary"), show_errors():
        tickets = {i.import_id: i for i in row.tickets}
        chosen = next(iter(tickets)) if len(tickets) == 1 else st.selectbox(
            "Ticket", list(tickets), format_func=lambda i: f"Entered {local_time(tickets[i].created_at, '%Y-%m-%d %H:%M:%S')}")
        st.write("This removes the ticket with its fills and FIX messages. It cannot be undone. Earlier analysis runs keep their figures.")
        if st.button("Yes, delete this ticket", key=f"delete_{chosen}"):
            app.tickets.delete(session_id, chosen)
            close()
            st.rerun()
