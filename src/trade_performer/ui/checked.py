"""The trades of the blotter with their findings. Every trade is checked as soon as it is there, whether it was entered or imported."""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import streamlit as st

from trade_performer.application.use_cases.blotter import BlotterRow
from trade_performer.application.use_cases.run_analysis import TradeCheck
from trade_performer.bootstrap import App
from trade_performer.infrastructure.persistence import repository as repo

from .common import TALL_ROW, counted, local_time, show_errors, value_text

NEVER = datetime.max.replace(tzinfo=UTC)


def load_blotter(app: App, session_id: UUID) -> tuple[list[BlotterRow], dict[str, TradeCheck]]:
    """The rows, and the findings by the key of a row. Fills change only with an import or a deleted ticket, so both are kept until then. The findings are also
    renewed when prices that were missing can be looked up again."""
    with app.db.session() as s:
        version = session_id, [i.import_id for i in repo.list_imports(s, session_id)]
    if st.session_state.get("blotter_rows", (None,))[0] != version:
        st.session_state.blotter_rows = version, app.blotter.rows(session_id)
        st.session_state.pop("blotter_checks", None)
    rows = st.session_state.blotter_rows[1]
    if st.session_state.get("blotter_checks", (datetime.now(UTC),))[0] <= datetime.now(UTC):
        checks = {}
        with show_errors(), st.spinner("Checking the trades…"):
            checks = app.run_analysis.check(session_id, [r.trade for r in rows if r.trade], [r.fills[0] for r in rows if r.trade is None])
        st.session_state.blotter_checks = min((c.again_at for c in checks.values() if c.again_at), default=NEVER) if checks else datetime.now(UTC), checks
    return rows, st.session_state.blotter_checks[1]


def in_short(c: TradeCheck | None) -> list[str]:
    """The findings of one trade by name, for the table and its filter."""
    if c is None:
        return ["Not checked"]
    return list(dict.fromkeys(value_text(f.finding_type.value) for f in c.findings)) or ["None" if c.has_prices else "Prices missing"]


def show_new_findings(app: App, session_id: UUID, import_id: UUID) -> None:
    """After an import: what was found in the trades that it brought or changed."""
    rows, checks = load_blotter(app, session_id)
    new = [(r, c) for r in rows if (c := checks.get(r.key)) and any(i.import_id == import_id for i in r.imports)]
    if not new:
        return
    found, missing = [(r, f) for r, c in new for f in c.findings], sum(not c.has_prices for _, c in new)
    flagged = len({r.key for r, _ in found})
    st.subheader("Findings", anchor=False)
    st.write(f"{counted(len(new))} analysed. " + (f"{flagged:,} {'has' if flagged == 1 else 'have'} findings." if found else "Nothing unusual was found."))
    if missing:
        st.caption(f"Market prices are missing for {counted(missing)}, so only a part of the rules could be applied there.")
    if found:
        st.dataframe([{"Symbol": r.fills[0].execution.symbol, "Opened": local_time(r.fills[0].execution.executed_at), "Finding": value_text(f.finding_type.value),
                       "Level": value_text(f.severity.value), "Details": f.message} for r, f in found], hide_index=True, row_height=TALL_ROW,
                     column_config={"Details": st.column_config.TextColumn(width=580), "Finding": st.column_config.TextColumn(width=170), "Level": st.column_config.TextColumn(width=70)})
