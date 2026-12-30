import pandas as pd
import streamlit as st

from trade_performer.application.use_cases.read_run import load_run
from trade_performer.application.use_cases.trade_ticket import TICKET
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.ui.charts import running_total
from trade_performer.ui.common import (
    counted,
    forget_choices,
    get_app,
    local_time,
    metric_card,
    page_header,
    page_link,
    run_picker,
    sentence,
    session_picker,
    show_errors,
    user_id,
    value_text,
)

app = get_app()
STATUS = {"COMPLETED": "Imported", "NOTHING_ACCEPTED": "No usable rows", "FAILED": "Failed, nothing stored"}


def new_session() -> None:
    with st.form("new_session", clear_on_submit=True, border=False):
        name = st.text_input("Session name", placeholder="Q1 execution review")
        simulated = st.checkbox("Simulated trading", help="Marks every result of this session as simulated, not live, trading")
        if st.form_submit_button("Create session", type="primary"):
            if name.strip():
                with app.db.session() as s:
                    st.session_state.session_id = repo.create_session(s, user_id(app), name.strip(), simulated).session_id
                forget_choices()
                st.rerun()
            st.warning("Give the session a name.")


def delete_session(session_id) -> None:
    st.write("This removes the session's imports, results, and conversations. It cannot be undone. Your original files are not touched.")
    sure = st.checkbox("Yes, delete everything in this session", key=f"sure_{session_id}")
    if st.button("Delete session", disabled=not sure):
        with app.db.session() as s:
            repo.delete_session(s, user_id(app), session_id)
        st.session_state.pop("session_id", None)
        forget_choices()
        st.rerun()


def latest_results(view) -> None:
    data = view.series()
    total = [float(x) for _, x, _ in data]
    pnl = "Net P&L" if view.basis == "NET" else "Gross P&L"
    cards = st.columns(5)
    for card, (label, name) in zip(cards, ((pnl, "total_pnl"), ("Win rate", "win_rate"), ("Expectancy per trade", "expectancy_per_trade"),
                                           ("Max drawdown", "max_drawdown"), ("Efficiency score", "efficiency_score"))):
        metric_card(card, label, view, name)
    left, right = st.columns([2, 1])
    with left.container(border=True, height="stretch"):
        st.subheader(f"Cumulative {pnl[0].lower()}{pnl[1:]}", anchor=False)
        frame = pd.DataFrame([{"trade": 0, "symbol": "Start", "exit": "", "pnl": 0.0, "total": 0.0, "drawdown": 0.0}] + [
            {"trade": i, "symbol": x.symbol, "exit": local_time(x.exit_at), "pnl": float(x.net_pnl if view.basis == "NET" else x.gross_pnl), "total": t, "drawdown": float(d)}
            for i, ((x, _, d), t) in enumerate(zip(data, total), 1)])
        st.altair_chart(running_total(frame, "total", pnl, 285), theme=None)
    with right.container(border=True, height="stretch"):
        st.subheader("Findings to review", anchor=False)
        kinds = pd.Series([f.finding_type for f in view.findings], dtype=str).value_counts()
        if kinds.empty:
            st.write("Nothing unusual was found.")
        else:
            st.dataframe([{"Finding": value_text(k), "Count": int(n)} for k, n in kinds.items()], hide_index=True,
                         column_config={"Count": st.column_config.NumberColumn(width="small")})
        page_link("views/02_Analysis.py", "Open the full analysis", ":material/arrow_forward:")
        page_link("views/04_Assistant.py", "Ask about these results", ":material/arrow_forward:")


session_id = session_picker(app)
if session_id is None:
    page_header("Welcome to TRADE PERFORMER", "Post-trade analytics for US equities: import your executions, measure how well they were executed, and get answers you can trace.")
    left, right = st.columns([3, 2], gap="large")
    with left.container(border=True):
        st.subheader("Create your first session", anchor=False)
        st.write("A session keeps one set of trades and its results together, for example a month, an account, or a strategy.")
        new_session()
    with right:
        for icon, title, text in ((":material/upload_file:", "Import", "CSV, JSON, or FIX, or trades that you enter by hand. Everything is validated before it is stored."),
                                  (":material/monitoring:", "Measure", "P&L, slippage, timing, and drawdown, by strategy, broker, and time of day."),
                                  (":material/forum:", "Ask", "Plain answers in which every figure is checked against your results.")):
            st.markdown(f"{icon} **{title}**  \n{text}")
    st.stop()

run_id = run_picker(app, session_id)
with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
    with st.container(width="content"):
        page_header("Overview", "The selected session at a glance")
    with st.container(horizontal=True, width="content"):
        with st.popover("New session", icon=":material/add:"):
            new_session()
        with st.popover("Delete session", icon=":material/delete:", type="tertiary"), show_errors():
            delete_session(session_id)
with show_errors(), app.db.session() as s:
    imports, runs = repo.list_imports(s, session_id), repo.list_runs(s, session_id)

view = load_run(app.db, session_id, run_id) if run_id else None
if view and any(x.status == "CLOSED" for x in view.trades):
    if view.is_synthetic:
        st.badge("Demo data, not real results", icon=":material/science:", color="orange")
    latest_results(view)
else:
    with st.container(border=True):
        done = any(i.accepted_count for i in imports)
        st.subheader("Next step: run an analysis" if done else "Next step: import your trades", anchor=False)
        st.write("Your trades are stored. Run the analysis to see P&L, execution quality, and findings." if done else
                 "Add a CSV, JSON, or FIX file with your executions, or enter a trade by hand in the blotter. You see everything before it is stored.")
        page_link("views/02_Analysis.py" if done else "views/01_Data_Import.py", "Go to Performance" if done else "Go to Import", ":material/arrow_forward:")
        page_link("views/06_Blotter.py", "Go to Blotter", ":material/arrow_forward:")

left, right = st.columns(2)
with left:
    st.subheader("Imports", anchor=False)
    tickets = sum(i.profile == TICKET and i.accepted_count > 0 for i in imports)
    imports = [i for i in imports if i.profile != TICKET]
    if imports:
        st.dataframe([{"File": i.file_name, "Status": STATUS.get(i.status, i.status), "Accepted": i.accepted_count, "Rejected": i.rejected_count,
                       "Duplicates": i.duplicate_count, "Imported": local_time(i.created_at), "Demo": i.is_synthetic, "Format": i.source_format} for i in imports], hide_index=True)
    else:
        st.info("Nothing has been imported yet.")
    if tickets:
        page_link("views/06_Blotter.py", f"{counted(tickets, 'trade ticket')} entered by hand", ":material/table_rows:")
with right:
    st.subheader("Recent runs", anchor=False)
    if runs:
        st.dataframe([{"Started": local_time(r.started_at), "Type": sentence(r.run_type), "Status": r.status.capitalize(), "Notices": len(r.warnings)} for r in runs[:10]],
                     hide_index=True)
    else:
        st.info("No analysis has been run yet.")
