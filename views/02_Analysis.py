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
    TALL_ROW,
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
from trade_performer.ui.costs import (
    LEGEND,
    VERDICTS,
    basis_text,
    cost_chart,
    cost_check,
    cost_summary,
    verdict,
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


def chance_note(m) -> None:
    """Says whether random groups would differ as much as these do. The figure belongs to the whole breakdown and is stored without a group."""
    if m is None or m.value is None:
        return
    cases = "fewer than 1" if m.value < 1 else f"{m.value:.0f}"
    if m.value >= CHANCE_LIMIT:
        st.info(f"**The difference in average P&L per trade may be only chance.** If the same {counted(m.sample_size)} were dealt out to these groups at random, the averages would "
                f"differ at least this much in {cases} of 100 cases. Collect more trades before you change anything because of it.", icon=":material/casino:")
    else:
        st.caption(f"The averages of these groups differ more than chance explains: with random groups, a difference this large appears in {cases} of 100 cases. "
                   "This does not say why they differ.")


def breakdown(view, group_by: str) -> None:
    stored = view.groups(group_by)
    chance = stored.pop(None, {}).get("group_difference_chance")
    groups = {g: m for g, m in stored.items() if m["trade_count"].sample_size}                         # A group with only open trades has no results yet
    if not groups:
        st.info("No closed trades have this information.")
        return
    groups = dict(sorted(groups.items(), key=lambda x: -float(x[1]["total_pnl"].value)))               # The same order as the chart
    minimum = view.run.parameters["config"]["sample"]["min_group"]
    rows = [{"group": value_text(g), "value": float(m["total_pnl"].value), "trades": m["trade_count"].sample_size} for g, m in groups.items()]
    columns = {"Trades": "trade_count", "Win rate": "win_rate", "Expectancy": "expectancy_per_trade", PNL: "total_pnl",
               "Slippage (bps)": "arrival_slippage_bps", "Above expected (bps)": "excess_slippage_bps", "Efficiency": "efficiency_score"}
    if not view.run.parameters.get("order_cost_model"):
        del columns["Above expected (bps)"]             # Only a trained model knows it, so without one this column would be empty
    present = {k: v for k, v in columns.items() if any(v in m for m in groups.values())}
    st.dataframe([{"Group": value_text(g), **{k: number(m.get(v)) for k, v in present.items()}} for g, m in groups.items()], hide_index=True, placeholder="N/A",
                 column_config={"Group": st.column_config.TextColumn(width="medium"), "Win rate": st.column_config.NumberColumn(format="%.1f%%"), "Expectancy": MONEY, PNL: MONEY,
                                "Slippage (bps)": st.column_config.NumberColumn(format="%.2f"),
                                "Above expected (bps)": st.column_config.NumberColumn(format="%+.2f", help="Slippage minus the expected cost, for the trades that have an expected cost. "
                                                                                      "A negative number is better than usual."),
                                "Efficiency": st.column_config.NumberColumn(format="%.1f")})
    small = [value_text(g) for g, m in groups.items() if m["trade_count"].sample_size < minimum]
    if small:
        st.caption(f"Fewer than {minimum} trades, so not comparable: {', '.join(small) if len(small) <= MOST_BARS else f'{len(small)} of {len(groups)} groups'}")
    if group_by in ("session", "peak_hour"):
        st.caption("A trade belongs to the time of its first entry.")
    chance_note(chance)
    checks, partly, ends = [], False, MOST_BARS // 2
    for g, m in groups.items():
        if c := cost_check(m):
            checks.append((value_text(g), c))
            partly |= c.trades < m["arrival_slippage_bps"].sample_size
    left, right = st.columns([2, 3], gap="large") if checks else (st.container(), None)
    with left:
        st.subheader(f"{PNL} by group", anchor=False)
        st.altair_chart(group_bars(pd.DataFrame(rows if len(rows) <= MOST_BARS else rows[:ends] + rows[-ends:]), PNL), theme=None)
        if len(rows) > MOST_BARS:
            st.caption(f"The chart shows the {ends} best and the {ends} worst of {len(rows)} groups. The table has all of them.")
    if checks:
        with right:
            st.subheader("Slippage and the normal range", anchor=False)
            cost_chart(checks)
            st.caption(LEGEND + (" Only trades with an expected cost are compared here, so the slippage can differ from the table." if partly else ""))


def order_costs(view) -> None:
    """Is the slippage of this run normal for its orders?"""
    c, m = cost_check({x.metric_name: x for x in view.metrics if x.group_by is None}), view.metric("expected_cost_bps")
    st.subheader("Slippage and the normal range", anchor=False, help="The expected cost is calculated from the price, the trading volume, and the daily price range of the "
                 "stock, the order value, the order type, the broker, and the time of day. The normal range is wider when the price moves more, for example just after the open.")
    if m is None:
        st.caption("This run was calculated before the app knew expected costs. Run the analysis again to see them.")
    elif not view.run.parameters["order_cost_model"]:
        st.caption("Not available, because the order cost model was not installed when this run was calculated. README.md shows how to create it, under \"Train the order cost model\". "
                   "Run the analysis again after that.")
    elif c is None:
        st.caption("Not available. It needs the order time, one-minute prices, and at least one closed trade with only market orders, limit orders that could be filled at once, or "
                   "algorithmic orders in regular trading hours.")
    else:
        with st.container(border=True):
            cost_summary(c, "These fills")
            st.caption(basis_text(c, f"Covers {c.trades:,} of {counted(len(closed), 'closed trade')}"))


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
CHANCE_LIMIT = 5                            # In percent: the usual limit below which a difference is not put down to chance
MOST_BARS = 12                              # With more groups, for example 60 symbols, the chart shows only the best and the worst
with st.container(horizontal=True, gap="small"):
    if view.is_synthetic:
        st.badge("Demo data, not real results", icon=":material/science:", color="orange", help="This run includes synthetic demo trades.")
    st.badge(counted(len(closed), "closed trade"), color="gray")
    st.badge(f"{min(x.exit_trade_date for x in closed)} to {max(x.exit_trade_date for x in closed)}", color="gray")
    st.badge("Net of fees" if NET else "Gross, some fees are unknown", color="gray" if NET else "orange")
    st.badge("New York time", color="gray")
if any(i.created_at > view.run.started_at and i.import_id not in view.run.import_ids for i in imports.values()):
    st.info("Trades were added after this analysis. To include them, open **New analysis** above and press **Run analysis**. Their findings are already in the blotter.")

st.subheader("Results", anchor=False)
for column, (label, name) in zip(st.columns(5), ((PNL, "total_pnl"), ("Win rate", "win_rate"), ("Expectancy per trade", "expectancy_per_trade"),
                                                 ("Payoff ratio", "payoff_ratio"), ("Max drawdown", "max_drawdown"))):
    metric_card(column, label, view, name)
st.subheader("Execution quality", anchor=False, help="Scores run from 0 to 100. Timing compares each fill with prices up to 30 minutes later. "
             "Those prices were not known at the time, so timing describes the past and is not a signal.")
for column, (label, name) in zip(st.columns(5), (("Efficiency score", "efficiency_score"), ("Arrival slippage", "arrival_slippage_bps"), ("Entry timing", "entry_timing_score"),
                                                 ("Exit timing", "exit_timing_score"), ("Trend alignment", "regime_alignment_rate"))):
    metric_card(column, label, view, name)
order_costs(view)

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
                      for f in view.findings if kind in ("All", f.finding_type)], hide_index=True, row_height=TALL_ROW, placeholder="",
                     column_config={"Finding": st.column_config.TextColumn(width=620), "Type": st.column_config.TextColumn(width=190),
                                    "Level": st.column_config.TextColumn(width=70), "Strategy": st.column_config.TextColumn(width=80)})
    else:
        st.success("Nothing unusual was found.")
    if skipped:
        st.caption("Not checked, because no limit is set: " + ", ".join(x.split(".")[1].replace("_", " ") for x in skipped))
with trades_tab:
    def quality(x, name):
        return number(view.trade_metrics.get(x.trade_id, {}).get(name), 1)

    def against_normal(x):
        code = verdict(view.trade_metrics.get(x.trade_id, {}).get("excess_slippage_bps"))
        return VERDICTS[code][0] if code else None
    table = pd.DataFrame([{"Symbol": x.symbol, "Side": value_text(x.direction), "Quantity": float(x.quantity), "Entry": local_time(x.entry_at), "Exit": local_time(x.exit_at),
                           "Entry price": float(x.avg_entry), "Exit price": float(x.avg_exit) if x.avg_exit else None,
                           PNL: None if x.gross_pnl is None else float(x.net_pnl if NET else x.gross_pnl), "Slippage (bps)": quality(x, "arrival_slippage_bps"),
                           "Expected (bps)": quality(x, "expected_cost_bps"), "Slippage is": against_normal(x), "Efficiency": quality(x, "efficiency_score"), "Trend": value_text(view.regimes[x.regime_id].label if x.regime_id in view.regimes else "UNAVAILABLE"),
                           "Strategy": x.strategy_id, "Broker": x.broker, "Status": sentence(x.status)} for x in view.trades])
    if not view.run.parameters.get("order_cost_model"):
        table = table.drop(columns=["Expected (bps)", "Slippage is"])
    loss = chart_colors()["loss_text"]
    st.dataframe(table.style.map(lambda v: f"color: {loss}" if v < 0 else "", subset=[PNL]), hide_index=True, placeholder="N/A", height=560 if len(table) > 14 else "auto",
                 column_config={"Entry price": MONEY, "Exit price": MONEY, PNL: MONEY, "Quantity": st.column_config.NumberColumn(format="localized"),
                                **{k: st.column_config.NumberColumn(format="%.1f") for k in ("Slippage (bps)", "Expected (bps)", "Efficiency")}})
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
    if costs := cost_check({x.metric_name: x for x in view.metrics if x.group_by is None}):
        st.subheader("Expected cost and normal range", anchor=False)
        st.markdown("The expected cost is calculated in the same way for every US stock and fund, because it does not depend on the symbol. The usual spread comes from the price of the "
                    "stock, and from its trading volume in USD and its daily price range on the 20 trading days before the trade. A new listing has fewer such days. Their number counts "
                    "as well, because the spread of a new listing is usually wider than that of an older stock that trades as much. No spread is below the smallest price step. The model "
                    "then calculates which part of the spread such an order usually pays, from its value, its type, the broker, and the time of day. The industry calls this measure "
                    "effective over quoted spread (E/Q). A large order also pays for moving the price itself.")
        st.markdown(f"The model learned this from {costs.basis}: monthly execution reports that brokers must publish. How the spread and the price movement change over the day comes "
                    "from one-minute prices and quotes of the whole US market. It covers regular trading hours. The expected cost is an average of many orders, not a promise for a "
                    "single one.")
    st.caption(f"Calculation method: version {view.run.formula_version}")
    with st.expander("Settings used for this run"):
        st.json(view.run.parameters)
