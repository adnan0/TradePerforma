"""Slippage beside the expected cost. The Performance page and the panel of a trade use the same words and the same chart."""
from __future__ import annotations

from collections.abc import Sequence

import pandas as pd
import streamlit as st

from trade_performer.presenters.costs import (
    LEGEND,
    NAMES,
    VERDICT_TEXT,
    CostCheck,
    basis_text,
    bps,
    calculated_from,
    compared,
    cost_check,
    verdict,
)

from .charts import cost_ranges

__all__ = ["LEGEND", "NAMES", "VERDICTS", "basis_text", "bps", "calculated_from", "cost_chart", "cost_check", "cost_summary", "verdict"]
LOOKS = {"WITHIN_NORMAL": ("gray", ":material/check:"), "ABOVE_NORMAL": ("orange", ":material/trending_up:"), "BELOW_NORMAL": ("green", ":material/trending_down:")}
# Code in the stored result -> (in a table, in a sentence, colour, icon)
VERDICTS = {code: (*words, *LOOKS[code]) for code, words in VERDICT_TEXT.items()}


def cost_chart(rows: Sequence[tuple[str, CostCheck]]) -> None:
    st.altair_chart(cost_ranges(pd.DataFrame([{
        "group": name, "slippage": c.slippage, "expected": c.expected, "low": c.low, "high": c.high, "trades": c.trades, "above": c.verdict == "ABOVE_NORMAL",
        "words": f"{bps(c.slippage)} bps" + (f", {VERDICTS[c.verdict][0].lower()}" if len(rows) > 1 else "")} for name, c in rows])), theme=None)


def cost_summary(c: CostCheck, fills: str) -> None:
    """`fills` names them at the start of the sentence, for example `Your fills`."""
    _, words, color, icon = VERDICTS[c.verdict]
    st.badge(words, icon=icon, color=color)
    st.markdown(compared(c, fills).replace("$", r"\$"))
    with st.container(gap=None):
        cost_chart([("", c)])
        st.caption(LEGEND)
