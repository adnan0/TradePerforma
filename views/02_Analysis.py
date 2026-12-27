from datetime import timedelta
from decimal import Decimal

import pandas as pd
import streamlit as st

from trade_performer.application.use_cases.read_run import load_run, trade_runs
from trade_performer.application.use_cases.run_analysis import AnalysisFilter
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.ui.charts import group_bars, running_total
from trade_performer.ui.common import (
    MEANING,
    WARNING_TEXT,
    explain,
    format_value,
    get_app,
    local_time,
    require_session,
    run_picker,
    show_errors,
)

app = get_app()
session_id = require_session(app)
st.title("Analysis")
with app.db.session() as s:
    imports = {i.import_id: i for i in repo.list_imports(s, session_id) if i.accepted_count}
if not imports:
    st.info("There is nothing to analyse yet. Import trades first.")
    st.stop()


def new_run() -> None:
    with app.db.session() as s:
        fills = repo.load_executions(s, session_id)
    if not fills:
        st.info("The imported files contain no active fills.")
        return
    days = [e.trade_date for e in fills]
    with st.form("run"):
        chosen = st.multiselect("Imported files", list(imports), default=list(imports), format_func=lambda i: imports[i].file_name)
        a, b, c, d = st.columns(4)
        start = a.date_input("From", value=None, min_value=min(days), max_value=max(days) + timedelta(days=5))
        end = b.date_input("To", value=None, min_value=min(days), max_value=max(days) + timedelta(days=5))
        equity = c.number_input("Starting equity (optional)", min_value=0.0, value=None, step=1000.0, help="Needed only for drawdown as a percentage")
        max_loss = d.number_input("Largest loss per trade (optional)", min_value=0.0, value=None, step=10.0, help="Trades that lose more are reported")
        a, b, c = st.columns(3)
        symbols = a.multiselect("Symbols", sorted({e.symbol for e in fills}))
        strategies = b.multiselect("Strategies", sorted({e.strategy_id for e in fills if e.strategy_id}))
        brokers = c.multiselect("Brokers", sorted({e.broker for e in fills if e.broker}))
        if st.form_submit_button("Run analysis", type="primary"):
            overrides = {"rules": {"max_loss_per_trade": str(max_loss)}} if max_loss else None
            with st.spinner("Calculating…"):
                r = app.run_analysis.execute(session_id, chosen, filters=AnalysisFilter(start, end, tuple(symbols), tuple(brokers), tuple(strategies)),
                                             overrides=overrides, starting_equity=Decimal(str(equity)) if equity else None)
            st.session_state.run_id = r.run_id
            st.rerun()


def tiles(view, names: list[tuple[str, str]]) -> None:
    for column, (label, name) in zip(st.columns(len(names)), names):
        m = view.metric(name)
        column.metric(label, format_value(m), help=f"{MEANING[name]} {explain(m)}.")
        if m is not None and m.value is not None and m.sample_size and m.unit != "count":
            column.caption(f"{m.sample_size} trades")
        elif m is None or m.value is None:
            column.caption("Data not available")


def group_table(view, group_by: str) -> None:
    groups = view.groups(group_by)
    rows, small = [], []
    for name, m in groups.items():
        n = m["trade_count"].sample_size
        if n < view.run.parameters["config"]["sample"]["min_group"]:
            small.append(name)
        if n:
            rows.append({"group": name, "value": float(m["total_pnl"].value), "trades": n})
    if not rows:
        st.info("No closed trades have this information.")
        return
    left, right = st.columns([2, 3])
    left.altair_chart(group_bars(pd.DataFrame(rows), f"{view.basis.capitalize()} result"), theme=None)
    columns = {"Trades": "trade_count", "Win rate": "win_rate", "Per trade": "expectancy_per_trade", "Total": "total_pnl",
               "Slippage": "arrival_slippage_bps", "Efficiency": "efficiency_score"}
    present = {k: v for k, v in columns.items() if any(v in m for m in groups.values())}
    right.dataframe([{"Group": g, **{k: format_value(m.get(v)) for k, v in present.items()}} for g, m in groups.items()], hide_index=True)
    if small:
        right.caption(f"Too few trades to compare: {', '.join(small)}")


with st.expander("New analysis", expanded=not trade_runs(app.db, session_id)), show_errors():
    new_run()
run_id = run_picker(app, session_id)
if run_id is None:
    st.stop()
view = load_run(app.db, session_id, run_id)
if view.is_synthetic:
    st.warning("This run includes synthetic demo trades. They are not real results.", icon=":material/science:")
closed = [x for x in view.trades if x.status == "CLOSED"]
if not closed:
    st.info("No closed trades match this selection.")
    st.stop()
st.caption(f"{len(closed)} closed trades, {min(x.exit_trade_date for x in closed)} to {max(x.exit_trade_date for x in closed)}. Results are {view.basis.lower()} of "
           f"fees. Times are New York time. Formula set {view.run.formula_version}." if view.basis == "NET" else
           f"{len(closed)} closed trades. Results are gross because some fees are unknown. Times are New York time. Formula set {view.run.formula_version}.")

tiles(view, [("Total result", "total_pnl"), ("Win rate", "win_rate"), ("Expectancy per trade", "expectancy_per_trade"), ("Payoff ratio", "payoff_ratio"),
             ("Largest drawdown", "max_drawdown")])
tiles(view, [("Efficiency score", "efficiency_score"), ("Slippage", "arrival_slippage_bps"), ("Entry timing", "entry_timing_score"),
             ("Exit timing", "exit_timing_score"), ("With the trend", "regime_alignment_rate")])
st.caption("Scores run from 0 to 100. Timing compares a fill with prices up to 30 minutes later, which nobody could know at the time, so it describes the past only.")

overview, groups_tab, findings_tab, trades_tab, sources_tab = st.tabs(["Overview", "Compare", "Findings", "Trades", "Sources and settings"])
with overview:
    data = pd.DataFrame([{"trade": 0, "symbol": "Start", "exit": "", "pnl": 0.0, "total": 0.0, "drawdown": 0.0}] + [
        {"trade": i, "symbol": x.symbol, "exit": local_time(x.exit_at), "pnl": float(x.net_pnl if view.basis == "NET" else x.gross_pnl), "total": float(total),
         "drawdown": float(dd)} for i, (x, total, dd) in enumerate(view.series(), 1)])
    st.subheader("Running total")
    st.altair_chart(running_total(data, "total", f"{view.basis.capitalize()} result"), theme=None)
    st.subheader("Drawdown")
    st.altair_chart(running_total(data, "drawdown", "Below earlier peak", 160), theme=None)
with groups_tab:
    names = {"Strategy": "strategy", "Broker": "broker", "Time of day": "session", "Peak or off-peak hours": "peak_hour", "Market trend": "regime",
             "Strategy and market trend": "strategy_regime",
             "Manual or algorithmic": "execution_type", "Direction": "direction", "Symbol": "symbol"}
    group_table(view, names[st.selectbox("Compare by", list(names))])
with findings_tab:
    skipped = view.run.parameters["not_evaluated"]
    if skipped:
        st.caption("Not checked because no limit is set: " + ", ".join(x.split(".")[1].replace("_", " ") for x in skipped))
    if view.findings:
        kinds = pd.Series([f.finding_type for f in view.findings]).value_counts()
        kind = st.selectbox("Type", ["All", *kinds.index], format_func=lambda k: "All" if k == "All" else f"{k.replace('_', ' ').capitalize()} ({kinds[k]})")
        st.dataframe([{"Type": f.finding_type.replace("_", " ").capitalize(), "Level": f.severity.capitalize(), "Strategy": f.strategy_id, "Finding": f.message}
                      for f in view.findings if kind in ("All", f.finding_type)], hide_index=True, row_height=52,
                     column_config={"Finding": st.column_config.TextColumn(width=560), "Type": st.column_config.TextColumn(width=150),
                                    "Level": st.column_config.TextColumn(width=70), "Strategy": st.column_config.TextColumn(width=80)})
    else:
        st.success("No rule was triggered.")
with trades_tab:
    def quality(x, name):
        m = view.trade_metrics.get(x.trade_id, {}).get(name)
        return None if m is None or m.value is None else round(float(m.value), 1)
    st.dataframe([{"Symbol": x.symbol, "Direction": x.direction, "Quantity": float(x.quantity), "Entry": local_time(x.entry_at), "Exit": local_time(x.exit_at),
                   "Entry price": float(x.avg_entry), "Exit price": float(x.avg_exit) if x.avg_exit else None,
                   "Result": None if x.gross_pnl is None else float(x.net_pnl if view.basis == "NET" else x.gross_pnl), "Status": x.status.capitalize(),
                   "Trend": view.regimes[x.regime_id].label.capitalize() if x.regime_id in view.regimes else "Unavailable",
                   "Slippage (bps)": quality(x, "arrival_slippage_bps"), "Efficiency": quality(x, "efficiency_score"), "Strategy": x.strategy_id,
                   "Broker": x.broker} for x in view.trades], hide_index=True)
with sources_tab:
    st.subheader("Market data")
    if view.sources:
        frame = pd.DataFrame([{"Symbol": r.symbol, "Interval": r.interval, "Provider": r.provider, "Dataset": r.dataset, "Coverage": r.coverage_label,
                               "Adjustment": r.adjustment_mode, "From": r.returned_start, "To": r.returned_end, "Notes": "; ".join(
                                   WARNING_TEXT.get(w, w) for w in r.warnings)} for r in view.sources])
        frame = frame.groupby(["Provider", "Dataset", "Coverage", "Interval", "Symbol", "Adjustment", "Notes"], as_index=False).agg({"From": "min", "To": "max"})
        frame[["From", "To"]] = frame[["From", "To"]].map(lambda x: local_time(x))
        st.dataframe(frame[["Symbol", "Interval", "From", "To", "Provider", "Adjustment", "Dataset", "Coverage", "Notes"]], hide_index=True)
    else:
        st.info("No market data was used, so slippage, timing, and trends are not available.")
    if view.run.warnings:
        st.subheader("Warnings")
        for w in view.run.warnings:
            st.markdown(f"- {w.split(': ', 1)[-1]}".replace("_", " "))
    with st.expander("Settings used for this run"):
        st.json(view.run.parameters)
