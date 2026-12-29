from datetime import UTC, timedelta
from decimal import Decimal

import pandas as pd
import streamlit as st

from trade_performer.application.use_cases.read_run import load_run, trade_runs
from trade_performer.application.use_cases.run_analysis import AnalysisFilter
from trade_performer.application.use_cases.trade_ticket import TICKET
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.ui.charts import chart_colors, group_bars, running_total
from trade_performer.ui.common import (
    WARNING_TEXT,
    counted,
    get_app,
    local_time,
    metric_card,
    page_header,
    page_link,
    require_session,
    run_picker,
    sentence,
    show_errors,
    value_text,
)

app = get_app()
session_id = require_session(app)
page_header("Performance", "P&L, execution quality, and rule findings for one analysis run")
with app.db.session() as s:
    imports = {i.import_id: i for i in repo.list_imports(s, session_id) if i.accepted_count}
if not imports:
    st.info("There is nothing to analyse yet. Import trades first, or enter one in the blotter.")
    page_link("views/01_Data_Import.py", "Go to Import", ":material/arrow_forward:")
    page_link("views/06_Blotter.py", "Go to Blotter", ":material/arrow_forward:")
    st.stop()


def new_run() -> None:
    with app.db.session() as s:
        fills = repo.load_executions(s, session_id)
    if not fills:
        st.info("There are no active fills in this session.")
        return
    days = [e.trade_date for e in fills]
    tickets = [i for i, x in imports.items() if x.profile == TICKET]
    sources = [*(i for i in imports if i not in tickets), *([TICKET] if tickets else [])]              # All tickets together are one choice
    with st.form("run", border=False):
        chosen = st.multiselect("Trades from", sources, default=sources, format_func=lambda i: f"Trade tickets ({len(tickets)})" if i == TICKET else imports[i].file_name)
        a, b, c, d = st.columns(4)
        start = a.date_input("From", value=None, min_value=min(days), max_value=max(days) + timedelta(days=5))
        end = b.date_input("To", value=None, min_value=min(days), max_value=max(days) + timedelta(days=5))
        equity = c.number_input("Starting equity in USD (optional)", min_value=0.0, value=None, step=1000.0, help="Needed only for drawdown as a percentage")
        max_loss = d.number_input("Loss limit per trade in USD (optional)", min_value=0.0, value=None, step=10.0, help="Trades that lose more are listed under Findings")
        a, b, c = st.columns(3)
        symbols = a.multiselect("Symbols", sorted({e.symbol for e in fills}), placeholder="All")
        strategies = b.multiselect("Strategies", sorted({e.strategy_id for e in fills if e.strategy_id}), placeholder="All")
        brokers = c.multiselect("Brokers", sorted({e.broker for e in fills if e.broker}), placeholder="All")
        if st.form_submit_button("Run analysis", type="primary"):
            overrides = {"rules": {"max_loss_per_trade": str(max_loss)}} if max_loss else None
            used = [x for i in chosen for x in (tickets if i == TICKET else [i])]
            with st.spinner("Calculating…"):
                r = app.run_analysis.execute(session_id, used, filters=AnalysisFilter(start, end, tuple(symbols), tuple(brokers), tuple(strategies)),
                                             overrides=overrides, starting_equity=Decimal(str(equity)) if equity else None)
            st.session_state.run_id = r.run_id
            st.rerun()


def bar_time(source, value) -> str:
    """Daily bars are stamped with midnight UTC of their trading day, so they get a date and no time."""
    return "" if value is None else str(value.astimezone(UTC).date()) if source.interval == "1d" else local_time(value)


def number(m, places: int = 2) -> float | None:
    return None if m is None or m.value is None else round(float(m.value), places)


def breakdown(view, group_by: str) -> None:
    groups = dict(sorted(view.groups(group_by).items(), key=lambda x: -float(x[1]["total_pnl"].value or 0)))          # The same order as the chart
    minimum = view.run.parameters["config"]["sample"]["min_group"]
    rows = [{"group": value_text(g), "value": float(m["total_pnl"].value), "trades": m["trade_count"].sample_size} for g, m in groups.items() if m["trade_count"].sample_size]
    if not rows:
        st.info("No closed trades have this information.")
        return
    left, right = st.columns([2, 3], gap="large")
    left.altair_chart(group_bars(pd.DataFrame(rows), PNL), theme=None)
    columns = {"Trades": "trade_count", "Win rate": "win_rate", "Expectancy": "expectancy_per_trade", PNL: "total_pnl",
               "Slippage (bps)": "arrival_slippage_bps", "Efficiency": "efficiency_score"}
    present = {k: v for k, v in columns.items() if any(v in m for m in groups.values())}
    right.dataframe([{"Group": value_text(g), **{k: number(m.get(v)) for k, v in present.items()}} for g, m in groups.items()], hide_index=True, placeholder="N/A",
                    column_config={"Win rate": st.column_config.NumberColumn(format="%.1f%%"), "Expectancy": MONEY, PNL: MONEY,
                                   "Slippage (bps)": st.column_config.NumberColumn(format="%.2f"), "Efficiency": st.column_config.NumberColumn(format="%.1f")})
    small = [value_text(g) for g, m in groups.items() if m["trade_count"].sample_size < minimum]
    if small:
        right.caption(f"Fewer than {minimum} trades, so not comparable: {', '.join(small)}")


with st.expander("New analysis", icon=":material/tune:", expanded=not trade_runs(app.db, session_id)), show_errors():
    new_run()
run_id = run_picker(app, session_id)
if run_id is None:
    st.stop()
view = load_run(app.db, session_id, run_id)
closed = [x for x in view.trades if x.status == "CLOSED"]
if not closed:
    st.info("No closed trades match this selection.")
    st.stop()
NET = view.basis == "NET"
PNL, MONEY = "Net P&L" if NET else "Gross P&L", st.column_config.NumberColumn(format="dollar")
with st.container(horizontal=True, gap="small"):
    if view.is_synthetic:
        st.badge("Demo data, not real results", icon=":material/science:", color="orange", help="This run includes synthetic demo trades.")
    st.badge(counted(len(closed), "closed trade"), color="gray")
    st.badge(f"{min(x.exit_trade_date for x in closed)} to {max(x.exit_trade_date for x in closed)}", color="gray")
    st.badge("Net of fees" if NET else "Gross, some fees are unknown", color="gray" if NET else "orange")
    st.badge("New York time", color="gray")

st.subheader("Results", anchor=False)
for column, (label, name) in zip(st.columns(5), ((PNL, "total_pnl"), ("Win rate", "win_rate"), ("Expectancy per trade", "expectancy_per_trade"),
                                                 ("Payoff ratio", "payoff_ratio"), ("Max drawdown", "max_drawdown"))):
    metric_card(column, label, view, name)
st.subheader("Execution quality", anchor=False, help="Scores run from 0 to 100. Timing compares each fill with prices up to 30 minutes later. "
             "Those prices were not known at the time, so timing describes the past and is not a signal.")
for column, (label, name) in zip(st.columns(5), (("Efficiency score", "efficiency_score"), ("Arrival slippage", "arrival_slippage_bps"), ("Entry timing", "entry_timing_score"),
                                                 ("Exit timing", "exit_timing_score"), ("Trend alignment", "regime_alignment_rate"))):
    metric_card(column, label, view, name)

curve_tab, groups_tab, findings_tab, trades_tab, sources_tab = st.tabs(["P&L curve", "Breakdown", f"Findings ({len(view.findings)})", "Trades", "Data and method"])
with curve_tab:
    data = pd.DataFrame([{"trade": 0, "symbol": "Start", "exit": "", "pnl": 0.0, "total": 0.0, "drawdown": 0.0}] + [
        {"trade": i, "symbol": x.symbol, "exit": local_time(x.exit_at), "pnl": float(x.net_pnl if NET else x.gross_pnl), "total": float(total),
         "drawdown": float(dd)} for i, (x, total, dd) in enumerate(view.series(), 1)])
    st.subheader(f"Cumulative {'net' if NET else 'gross'} P&L", anchor=False)
    st.altair_chart(running_total(data, "total", PNL), theme=None)
    st.subheader("Drawdown", anchor=False)
    st.altair_chart(running_total(data, "drawdown", "Below earlier peak", 160), theme=None)
with groups_tab:
    names = {"Strategy": "strategy", "Broker": "broker", "Time of day": "session", "Peak and off-peak hours": "peak_hour", "Market trend": "regime",
             "Strategy and market trend": "strategy_regime", "Manual and algorithmic": "execution_type", "Direction": "direction", "Symbol": "symbol"}
    breakdown(view, names[st.selectbox("Break down by", list(names), width=320)])
with findings_tab:
    skipped = view.run.parameters["not_evaluated"]
    if view.findings:
        kinds = pd.Series([f.finding_type for f in view.findings]).value_counts()
        kind = st.selectbox("Type", ["All", *kinds.index], format_func=lambda k: "All types" if k == "All" else f"{value_text(k)} ({kinds[k]})", width=320)
        st.dataframe([{"Type": value_text(f.finding_type), "Level": value_text(f.severity), "Strategy": f.strategy_id, "Finding": f.message}
                      for f in view.findings if kind in ("All", f.finding_type)], hide_index=True, row_height=52, placeholder="",
                     column_config={"Finding": st.column_config.TextColumn(width=620), "Type": st.column_config.TextColumn(width=190),
                                    "Level": st.column_config.TextColumn(width=70), "Strategy": st.column_config.TextColumn(width=80)})
    else:
        st.success("No rule was triggered.")
    if skipped:
        st.caption("Not checked, because no limit is set: " + ", ".join(x.split(".")[1].replace("_", " ") for x in skipped))
with trades_tab:
    def quality(x, name):
        return number(view.trade_metrics.get(x.trade_id, {}).get(name), 1)
    table = pd.DataFrame([{"Symbol": x.symbol, "Side": value_text(x.direction), "Quantity": float(x.quantity), "Entry": local_time(x.entry_at), "Exit": local_time(x.exit_at),
                           "Entry price": float(x.avg_entry), "Exit price": float(x.avg_exit) if x.avg_exit else None,
                           PNL: None if x.gross_pnl is None else float(x.net_pnl if NET else x.gross_pnl), "Slippage (bps)": quality(x, "arrival_slippage_bps"),
                           "Efficiency": quality(x, "efficiency_score"), "Trend": value_text(view.regimes[x.regime_id].label if x.regime_id in view.regimes else "UNAVAILABLE"),
                           "Strategy": x.strategy_id, "Broker": x.broker, "Status": sentence(x.status)} for x in view.trades])
    loss = chart_colors()["loss_text"]
    st.dataframe(table.style.map(lambda v: f"color: {loss}" if v < 0 else "", subset=[PNL]), hide_index=True, placeholder="N/A", height=560 if len(table) > 14 else "auto",
                 column_config={"Entry price": MONEY, "Exit price": MONEY, PNL: MONEY, "Quantity": st.column_config.NumberColumn(format="localized"),
                                "Slippage (bps)": st.column_config.NumberColumn(format="%.1f"), "Efficiency": st.column_config.NumberColumn(format="%.1f")})
with sources_tab:
    st.subheader("Market data", anchor=False)
    if view.sources:
        frame = pd.DataFrame([{"Symbol": r.symbol, "Interval": r.interval, "Provider": r.provider, "Dataset": r.dataset, "Coverage": r.coverage_label,
                               "Adjustment": r.adjustment_mode, "From": bar_time(r, r.returned_start), "To": bar_time(r, r.returned_end), "Notes": "; ".join(
                                   WARNING_TEXT.get(w, w) for w in r.warnings)} for r in view.sources])
        frame = frame.groupby(["Provider", "Dataset", "Coverage", "Interval", "Symbol", "Adjustment", "Notes"], as_index=False).agg({"From": "min", "To": "max"})
        st.dataframe(frame[["Symbol", "Interval", "From", "To", "Provider", "Adjustment", "Dataset", "Coverage", "Notes"]], hide_index=True)
    else:
        st.info("No market data was used, so slippage, timing, and trends are not available.")
    if view.run.warnings:
        st.subheader("Notices", anchor=False)
        for w in view.run.warnings:
            st.markdown(f"- {w.split(': ', 1)[-1]}".replace("_", " "))
    st.caption(f"Calculation method: version {view.run.formula_version}")
    with st.expander("Settings used for this run"):
        st.json(view.run.parameters)
