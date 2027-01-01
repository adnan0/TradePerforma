"""The trades of the blotter with their findings. Every trade is checked as soon as it is there, whether it was entered or imported."""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import streamlit as st

from trade_performer.application.use_cases.blotter import BlotterRow
from trade_performer.application.use_cases.blotter_desk import BlotterView
from trade_performer.application.use_cases.run_analysis import TradeCheck
from trade_performer.bootstrap import App
from trade_performer.presenters.imports import missing_prices_text, new_trades_text
from trade_performer.presenters.trades import in_short

from .common import TALL_ROW, local_time, show_errors, value_text

__all__ = ["in_short", "load_blotter", "show_new_findings"]
NEVER = datetime.max.replace(tzinfo=UTC)


def load_blotter(app: App, session_id: UUID) -> tuple[list[BlotterRow], dict[str, TradeCheck]]:
    """The rows, and the findings by the key of a row. Fills change only with an import or a deleted ticket, so both are kept until then. The findings are also
    renewed when prices that were missing can be looked up again."""
    version = session_id, [i.import_id for i in app.blotter.imports(session_id)]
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


def show_new_findings(app: App, session_id: UUID, import_id: UUID) -> None:
    """After an import: what was found in the trades that it brought or changed."""
    rows, checks = load_blotter(app, session_id)
    new = BlotterView(rows, checks, net=True).of_import(import_id)
    if not new:
        return
    found = [(r, f) for r, c in new for f in c.findings]
    st.subheader("Findings", anchor=False)
    st.write(new_trades_text(new))
    if missing := missing_prices_text(new):
        st.caption(missing)
    if found:
        st.dataframe([{"Symbol": r.fills[0].execution.symbol, "Opened": local_time(r.fills[0].execution.executed_at), "Finding": value_text(f.finding_type.value),
                       "Level": value_text(f.severity.value), "Details": f.message} for r, f in found], hide_index=True, row_height=TALL_ROW,
                     column_config={"Details": st.column_config.TextColumn(width=580), "Finding": st.column_config.TextColumn(width=170), "Level": st.column_config.TextColumn(width=70)})
