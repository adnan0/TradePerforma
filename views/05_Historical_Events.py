import streamlit as st

from trade_performer.application.use_cases.read_run import load_run
from trade_performer.ui.common import (
    format_value,
    get_app,
    page_header,
    page_link,
    require_session,
    run_picker,
    show_errors,
)

app = get_app()
session_id = require_session(app)
page_header("Historical events", "Market conditions in a past event next to those in your own trading period")
with show_errors():
    events = {e.event_id: e for e in app.events.active_events()}        # Refused by the service when the feature is off
    run_id = run_picker(app, session_id)
    if not events:
        st.info("No event is active yet. An event needs a checked source before it can be used.")
        st.stop()
    if run_id is None:
        st.info("Run an analysis first.")
        page_link("views/02_Analysis.py", "Go to Performance", ":material/arrow_forward:")
        st.stop()
    a, b = st.columns([3, 1])
    event = events[a.selectbox("Event", list(events), format_func=lambda i: f"{events[i].name} ({events[i].start_date} to {events[i].end_date})")]
    symbol = b.selectbox("Symbol", sorted({x.symbol for x in load_run(app.db, session_id, run_id).trades}))
    st.write(event.description)
    for ref in event.source_references:
        st.caption(f"Source: {ref}")
    if st.button("Compare", type="primary"):
        with st.spinner("Loading market data…"):
            r = app.events.execute(event.event_id, symbol, session_id, run_id)
        st.subheader(f"{symbol}: market conditions in the two periods", anchor=False)

        def show(value, unit):
            return "N/A" if value is None else f"{value:.2f}{unit}"
        e, u = r.event_period, r.user_period
        st.dataframe([{"Measure": label, f"Event ({e.start} to {e.end})": show(getattr(e, k), unit), f"Your period ({u.start} to {u.end})": show(getattr(u, k), unit)}
                      for label, k, unit in (("Total return", "total_return_pct", "%"), ("Volatility, yearly rate", "annualized_volatility_pct", "%"),
                                             ("Largest fall from a peak", "max_drawdown_pct", "%"), ("Volume compared with the 60 days before", "relative_volume", "×"))]
                     + [{"Measure": "Trading days", f"Event ({e.start} to {e.end})": str(e.trading_days), f"Your period ({u.start} to {u.end})": str(u.trading_days)}],
                     hide_index=True)
        st.subheader("Your results in the selected run", anchor=False)
        view = load_run(app.db, session_id, run_id)
        st.dataframe([{"Measure": label, "Value": format_value(view.metric(name)), "Trades": r.user_metrics[name]["sample_size"]}
                      for label, name in (("Net P&L" if view.basis == "NET" else "Gross P&L", "total_pnl"), ("Win rate", "win_rate"), ("Expectancy per trade", "expectancy_per_trade"),
                                          ("Max drawdown", "max_drawdown")) if name in r.user_metrics], hide_index=True)
        st.caption(f"Market data: {r.provider}. {r.coverage}. Adjustment: {r.adjustment}.")
        for text in r.limitations:
            st.markdown(f"- {text}")
