from zlib import crc32

import pandas as pd
import streamlit as st

from trade_performer.application.use_cases.blotter import UNMATCHED, BlotterRow
from trade_performer.application.use_cases.run_analysis import AnalysisFilter
from trade_performer.domain.enums import PnlBasis
from trade_performer.domain.services.metrics import choose_basis
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.ui.charts import chart_colors
from trade_performer.ui.common import (
    counted,
    get_app,
    local_time,
    page_header,
    page_link,
    require_session,
    show_errors,
    value_text,
)
from trade_performer.ui.ticket import new_trade
from trade_performer.ui.trade_panel import trade_panel, worked_by

app = get_app()
session_id = require_session(app)
STATUS = {"CLOSED": "Closed", "OPEN": "Open", UNMATCHED: "Unmatched"}


def load() -> list[BlotterRow]:
    """Fills change only with an import or a deleted ticket, so the trades are built again only then."""
    with app.db.session() as s:
        version = session_id, [i.import_id for i in repo.list_imports(s, session_id)]
    if st.session_state.get("blotter_rows", (None,))[0] != version:
        st.session_state.blotter_rows = version, app.blotter.rows(session_id)
    return st.session_state.blotter_rows[1]


def find(rows: list[BlotterRow], fill: str | None) -> BlotterRow | None:
    """The trade that this fill opened, or the one that it belongs to."""
    return next((r for r in rows if r.key == fill), None) or next((r for r in rows if fill in {str(f.execution.execution_id) for f in r.fills}), None)


def filtered(rows: list[BlotterRow]) -> list[BlotterRow]:
    """Each filter offers every value that occurs, so a choice in one filter never removes a choice in another. An empty filter lets everything through."""
    names = {"Symbol": lambda r: [r.fills[0].execution.symbol], "Broker": lambda r: [r.fills[0].execution.broker or "Not recorded"], "Source": lambda r: r.sources,
             "Execution": lambda r: [*worked_by(r), *(value_text(f.execution.execution_type.value) for f in r.fills)], "Status": lambda r: [STATUS[r.status]]}
    version, left = st.session_state.get("blotter_filters", 0), rows
    for column, (label, values) in zip(st.columns(len(names)), names.items()):
        chosen = column.multiselect(label, sorted({v for r in rows for v in values(r)}), placeholder="All", key=f"blotter_{label}_{version}")
        left = [r for r in left if not chosen or set(chosen) & set(values(r))]
    return left


def line(r: BlotterRow, net: bool) -> dict:
    x, first = r.trade, r.fills[0].execution
    pnl = None if x is None else x.net_pnl if net else x.gross_pnl
    return {"Analysis": "Analysis", "Symbol": first.symbol, "Side": value_text(x.direction.value) if x else "Sell", "Quantity": float(x.quantity if x else r.fills[0].quantity),
            "Opened": local_time(x.entry_at) if x else None, "Closed": local_time(x.exit_at if x else first.executed_at) or None,
            "Entry price": float(x.avg_entry) if x else None, "Exit price": float(first.price) if x is None else float(x.avg_exit) if x.exit_at else None,
            PNL: None if pnl is None else float(pnl), "Status": STATUS[r.status], "Execution": ", ".join(worked_by(r)),
            "Source": ", ".join(r.sources), "Broker": first.broker, "Strategy": first.strategy_id}


def open_analysis(keys: list[str]) -> None:
    st.session_state.blotter_open = keys[st.session_state.blotter_click.row]


def close_analysis() -> None:
    st.session_state.pop("blotter_open", None)


def analyse(keys: list[str]) -> None:
    with st.spinner("Calculating…"):
        st.session_state.run_id = app.run_analysis.execute(session_id, filters=AnalysisFilter(trades=tuple(keys))).run_id
    st.switch_page("views/02_Analysis.py")


def table(rows: list[BlotterRow], opened: BlotterRow | None) -> None:
    keys, numbers = [r.key for r in rows], ("Quantity", "Entry price", "Exit price", PNL)
    frame = pd.DataFrame([line(r, NET) for r in rows]).astype(dict.fromkeys(numbers, float))      # Also when no trade has a result yet
    bar = st.container(horizontal=True, vertical_alignment="center")
    loss, mark = chart_colors()["loss_text"], "background-color: #257de022"
    style = frame.style.map(lambda v: f"color: {loss}" if v < 0 else "", subset=[PNL])
    if opened and opened.key in keys:
        style = style.apply(lambda r: [mark] * len(r) if r.name == keys.index(opened.key) else [""] * len(r), axis=1)
    money, compact = st.column_config.NumberColumn(format="dollar"), ["Analysis", "Symbol", "Side", "Opened", PNL, "Status", "Source"]
    event = st.dataframe(
        style, hide_index=True, placeholder="N/A", height=620 if len(frame) > 16 else "auto", column_order=compact if opened else None, on_select="rerun",
        selection_mode="multi-row", key=f"blotter_table_{crc32(''.join(keys).encode())}",         # A tick belongs to a row number, so other rows need another table
        column_config={"Analysis": st.column_config.ButtonColumn("", on_click=open_analysis, args=(keys,), key="blotter_click", width=90), "Entry price": money,
                       "Exit price": money, PNL: money, "Quantity": st.column_config.NumberColumn(format="localized")})
    ticked = [rows[i] for i in event.selection.rows if i < len(rows)]
    chosen, ready = [r.key for r in ticked if r.trade], any(r.status == "CLOSED" for r in ticked)      # A run without a closed trade would have no results
    hint = "" if ready else ". Tick at least one closed trade, because open trades have no result yet." if ticked else "" if opened else \
        ". Tick the first column to analyse several trades together."
    with bar, show_errors():
        if st.button(f"Analyse {len(chosen)} selected" if ready else "Analyse selected", icon=":material/monitoring:", disabled=not ready):
            analyse(chosen)
        st.caption(counted(len(rows)) + hint)


rows = load()
with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
    with st.container(width="content"):
        page_header("Blotter", "All trades of this session: entered here, or imported from your brokers' files and FIX logs. New York time.")
    with st.container(horizontal=True, width="content", vertical_alignment="center"):
        if st.button("New trade", type="primary", icon=":material/add:"):
            new_trade(app, session_id, rows)
        page_link("views/01_Data_Import.py", "Import trades", ":material/upload_file:")
if not rows:
    st.info("There are no trades yet. Enter one with **New trade**, or import a file.")
    st.stop()

NET = choose_basis([r.trade for r in rows if r.trade]) is PnlBasis.NET
PNL = "Net P&L" if NET else "Gross P&L"
shown, opened = filtered(rows), find(rows, st.session_state.get("blotter_open"))

window = st.columns([3, 2] if opened else 1, gap="medium")      # The table is always in the first column, so it keeps its order when the panel opens
with window[0]:
    if shown:
        table(shown, opened)
    else:
        st.info("No trades match these filters.")
if opened:
    with window[1]:
        trade_panel(app, session_id, opened, NET, close_analysis, lambda: new_trade(app, session_id, rows, opened.trade))
