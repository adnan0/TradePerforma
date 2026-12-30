import csv
import io

import streamlit as st

from trade_performer.domain.enums import FixStatus, ImportProfile, RecordStatus, SourceFormat
from trade_performer.domain.policies.validation import EXECUTION_FIELDS, OPTIONAL_FIELDS, ROUND_TRIP_FIELDS, RowRules
from trade_performer.infrastructure.ingestion.tabular import suggest_mapping
from trade_performer.ui.checked import show_new_findings
from trade_performer.ui.common import (
    get_app,
    local_time,
    page_header,
    page_link,
    require_session,
    show_errors,
    value_text,
)

app = get_app()
session_id = require_session(app)
page_header("Import", "Add executions from a file or a FIX log. Every row is validated and shown to you before anything is stored.")
ZONES = ["Choose…", "America/New_York", "UTC", "America/Chicago", "America/Los_Angeles", "Europe/London", "Asia/Karachi"]
PROFILE_TEXT = {ImportProfile.EXECUTION: "One fill per row", ImportProfile.ROUND_TRIP: "One completed trade per row, with entry and exit"}


def trades_tab() -> None:
    file = st.file_uploader("Trade file", type=["csv", "json"], key="trade_file")
    if file is None:
        st.session_state.pop("preview", None)
        return
    content, fmt = file.getvalue(), SourceFormat.JSON if file.name.lower().endswith(".json") else SourceFormat.CSV
    table = app.import_trades.read(content, fmt)
    first = suggest_mapping(table)
    st.subheader("File format", anchor=False)
    left, right = st.columns(2, gap="large")
    profile = left.radio("Row type", list(ImportProfile), index=list(ImportProfile).index(first.profile), format_func=PROFILE_TEXT.get)
    zone = right.selectbox("Timezone, for times without an offset", ZONES, index=ZONES.index(table.source_timezone) if table.source_timezone in ZONES else 0)
    time_format = right.text_input("Date format, if the times are not recognised", placeholder="%m/%d/%Y %H:%M:%S")
    suggestion = suggest_mapping(table, profile)
    required = EXECUTION_FIELDS if profile is ImportProfile.EXECUTION else ROUND_TRIP_FIELDS
    mapping = {}
    with st.expander("Column mapping", icon=":material/table_chart:", expanded=bool(suggestion.missing or suggestion.ambiguous)):
        for name, columns in suggestion.ambiguous.items():
            st.warning(f"More than one column could be **{name.replace('_', ' ')}**: {', '.join(columns)}. Choose one.")
        slots = st.columns(3)
        for i, name in enumerate([*required, *(f for f in OPTIONAL_FIELDS if f not in required)]):
            options = ["", *table.columns]
            chosen = slots[i % 3].selectbox(name.replace("_", " ").capitalize() + (" *" if name in required else ""), options,
                                            index=options.index(suggestion.mapping.get(name, "")), key=f"map_{file.file_id}_{profile}_{name}")
            if chosen:
                mapping[name] = chosen
    sell_short = profile is ImportProfile.EXECUTION and st.checkbox(
        "A SELL can also open a short position", help="Tick this only if your source does not mark short sales separately.")
    synthetic = st.checkbox("Mark as demo data", help="Results from this file are then labelled as demo data everywhere.", value=file.name.startswith("demo_"))
    missing = [f for f in required if f not in mapping]
    if missing:
        st.info("Choose a column for: " + ", ".join(f.replace("_", " ") for f in missing))
        return
    if st.button("Validate file", type="primary"):
        rules = RowRules(profile, None if zone == ZONES[0] else zone, time_format or None, {}, sell_short)
        with st.spinner("Checking the rows…"):
            st.session_state.preview = file.file_id, app.import_trades.preview(session_id, file.name, content, fmt, mapping, rules)
    saved = st.session_state.get("preview")
    if saved and saved[0] == file.file_id:
        show_preview(saved[1], synthetic)


def show_preview(preview, synthetic: bool) -> None:
    counts = [preview.count(x) for x in (RecordStatus.ACCEPTED, RecordStatus.REJECTED, RecordStatus.DUPLICATE, RecordStatus.CANDIDATE)]
    st.subheader("Review", anchor=False)
    for column, label, n in zip(st.columns(4), ("Ready to import", "Rejected", "Already imported", "Possible duplicates"), counts):
        column.metric(label, f"{n:,}", border=True)
    good = [e for r in preview.rows if r.status is RecordStatus.ACCEPTED for e in r.executions]
    if good:
        st.caption("The first rows as they will be stored, in New York time")
        st.dataframe([{"Time": local_time(e.executed_at, "%Y-%m-%d %H:%M:%S"), "Symbol": e.symbol, "Side": e.side.value.replace("_", " ").capitalize(), "Quantity": float(e.quantity),
                       "Price": float(e.price), "Fees": None if e.fees is None else float(e.fees), "Time of day": value_text(e.market_session.value),
                       "Broker": e.broker, "Strategy": e.strategy_id} for e in good[:20]], hide_index=True, placeholder="N/A")
        if any(e.fees is None for e in good):
            st.warning("Some rows have no fee. Results will be shown gross, because an unknown fee is not treated as zero.")
    bad = [{"row": r.position, "field": e.field, "value": e.original, "reason": e.reason, "code": e.code} for r in preview.rows for e in r.errors]
    if bad:
        st.subheader("Rejected rows", anchor=False)
        st.dataframe(bad, hide_index=True, column_config={k: k.capitalize() for k in bad[0]})
        out = io.StringIO()
        writer = csv.DictWriter(out, bad[0].keys())
        writer.writeheader()
        # A leading quote stops spreadsheet programs from running a value as a formula.
        writer.writerows({k: f"'{v}" if str(v).startswith(("=", "+", "-", "@")) else v for k, v in b.items()} for b in bad)
        st.download_button("Download rejected rows", out.getvalue(), "rejected_rows.csv", "text/csv", icon=":material/download:")
    accept = []
    candidates = [r for r in preview.rows if r.status is RecordStatus.CANDIDATE]
    if candidates:
        st.warning("These rows match another fill exactly but have no execution ID. Keep the ones that are separate fills.")
        accept = st.multiselect("Rows to keep", [r.position for r in candidates])
    repeat = preview.repeat_of is not None and st.checkbox("This file was imported before. Import it again.")
    if st.button("Import trades", type="primary", disabled=not (counts[0] or accept) or (preview.repeat_of is not None and not repeat)):
        with st.spinner("Importing…"):
            done = app.import_trades.commit(session_id, preview, accept_candidates=accept, confirm_repeat=repeat, is_synthetic=synthetic)
        st.session_state.pop("preview")
        st.success(f"Imported {done.accepted:,} rows. {done.rejected:,} were rejected and {done.duplicates:,} were duplicates.")
        show_new_findings(app, session_id, done.import_id)
        page_link("views/06_Blotter.py", "See the trades in the blotter", ":material/arrow_forward:")
        page_link("views/02_Analysis.py", "Run the analysis", ":material/arrow_forward:")


def fix_tab() -> None:
    file = st.file_uploader("FIX log", type=["fix", "log", "txt"], key="fix_file")
    pasted = st.text_area("Or paste messages", height=120, placeholder="8=FIX.4.4|9=119|35=D|…")
    content = file.getvalue() if file else pasted.encode()
    if not content.strip():
        return
    with st.spinner("Reading the messages…"):
        result = app.import_fix.preview(session_id, content)
    counts = result.status_counts
    repeats = counts[FixStatus.DUPLICATE] + counts[FixStatus.REPLAY]
    for column, label, n in zip(st.columns(4), ("Messages", "Valid", "Repeats", "Orders"),
                                (len(result.messages), counts[FixStatus.VALID], repeats, len(result.orders))):
        column.metric(label, f"{n:,}", border=True)
    st.subheader("Orders", anchor=False)
    st.dataframe([{"Order": o.root_cl_ord_id, "Symbol": o.symbol, "Side": o.side.value.replace("_", " ").capitalize() if o.side else None,
                   "Status": o.status.value.replace("_", " ").capitalize(),
                   "Ordered": float(o.order_qty) if o.order_qty else None, "Filled": float(o.cum_qty),
                   "Average price": float(o.avg_price) if o.avg_price else None, "Fills": len(o.active), "Sent": local_time(o.order_time, "%Y-%m-%d %H:%M:%S"),
                   "Notes": "; ".join(o.warnings)} for o in result.orders], hide_index=True)
    with st.expander("Messages"):
        st.dataframe([{"No.": m.sequence_no, "Type": m.msg_type, "Result": m.status.value.replace("_", " ").capitalize(), "Reason": m.reason, "Order": m.get(11)} for m in result.messages],
                     hide_index=True)
    for number, _, text in result.warnings:
        st.warning(f"Message {number}: {text}")
    synthetic = st.checkbox("Mark as demo data", value=bool(file and file.name.startswith("demo_")), key="fix_synthetic")
    repeat = st.checkbox("Import again if this log was imported before", key="fix_repeat")
    if st.button("Import log", type="primary"):
        with st.spinner("Importing…"):
            done = app.import_fix.execute(session_id, file.name if file else "pasted.fix", content, confirm_repeat=repeat, is_synthetic=synthetic)
        st.success(f"Stored {len(done.messages):,} messages and {sum(len(o.active) for o in done.orders):,} fills.")
        show_new_findings(app, session_id, done.import_id)
        page_link("views/06_Blotter.py", "See the trades in the blotter", ":material/arrow_forward:")
        page_link("views/02_Analysis.py", "Run the analysis", ":material/arrow_forward:")


trades, fix = st.tabs(["CSV or JSON file", "FIX messages"])
with trades, show_errors():
    trades_tab()
with fix, show_errors():
    fix_tab()
