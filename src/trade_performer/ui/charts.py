"""Charts for the analysis page. Colours are the validated default set: blue for the series, and blue and red for gains and losses."""
from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

LIGHT = {"series": "#257de0", "loss": "#ec4647", "loss_text": "#c42b2c", "text": "#666666", "strong": "#191919", "grid": "#e6e6e6", "surface": "#ffffff"}
DARK = {"series": "#338ced", "loss": "#eb6263", "loss_text": "#f28b8c", "text": "#9c9c9c", "strong": "#efefef", "grid": "#333333", "surface": "#12161c"}


def chart_colors() -> dict[str, str]:
    return DARK if st.context.theme.type == "dark" else LIGHT


def _finish(chart: alt.Chart | alt.LayerChart, height: int) -> alt.LayerChart:
    c = chart_colors()
    return (chart.properties(height=height).configure_view(strokeWidth=0)
            .configure_axis(gridColor=c["grid"], domainColor=c["grid"], tickColor=c["grid"], labelColor=c["text"], titleColor=c["text"],
                            labelFontSize=12, titleFontSize=12, titleFontWeight="normal", gridWidth=1))


def running_total(data: pd.DataFrame, column: str, title: str, height: int = 220) -> alt.LayerChart:
    """A line (running result) or a line over a light wash (drawdown), one point for each closed trade, with a hover rule."""
    c = chart_colors()
    x = alt.X("trade:Q", title="Closed trades in exit order", axis=alt.Axis(grid=False, tickMinStep=1, format="d"),
              scale=alt.Scale(domain=[0, int(data["trade"].max())], nice=False))
    y = alt.Y(f"{column}:Q", title=title, axis=alt.Axis(format="$,.0f", tickCount=5))
    near = alt.selection_point(nearest=True, on="pointerover", encodings=["x"], empty=False, clear="pointerout")
    base = alt.Chart(data).encode(x=x, y=y)
    line = base.mark_line(color=c["series"], strokeWidth=2, strokeJoin="round", strokeCap="round")
    layers = [line]
    if column == "drawdown":
        layers.insert(0, base.mark_area(color=c["series"], opacity=0.1))
    tooltip = [alt.Tooltip("trade:Q", title="Trade"), alt.Tooltip("symbol:N", title="Symbol"), alt.Tooltip("exit:N", title="Exit (New York)"),
               alt.Tooltip("pnl:Q", title="P&L", format="$,.2f"), alt.Tooltip("total:Q", title="Cumulative P&L", format="$,.2f"),
               alt.Tooltip("drawdown:Q", title="Drawdown", format="$,.2f")]
    rule = alt.Chart(data).mark_rule(color=c["text"], strokeWidth=1).encode(
        x=x, opacity=alt.condition(near, alt.value(0.6), alt.value(0)), tooltip=tooltip).add_params(near)
    dot = base.mark_point(filled=True, size=80, color=c["series"], stroke=c["surface"], strokeWidth=2).encode(
        opacity=alt.condition(near, alt.value(1), alt.value(0)))
    return _finish(alt.layer(*layers, rule, dot), height)


def group_bars(data: pd.DataFrame, title: str) -> alt.LayerChart:
    """Result by group. Colour shows gain or loss, and the label and the direction of the bar say the same."""
    c = chart_colors()
    data = data.sort_values("value", ascending=False)
    y = alt.Y("group:N", title=None, sort=list(data["group"]), axis=alt.Axis(ticks=False, domain=False, labelLimit=220))
    low, high = min(0, data["value"].min()), max(0, data["value"].max())
    pad = (high - low) * 0.3 or 1                      # Room for the value label beyond the longest bar
    x = alt.X("value:Q", title=title, axis=alt.Axis(format="$,.0f", tickCount=4),
              scale=alt.Scale(domain=[low - (pad if low < 0 else 0), high + (pad if high > 0 else 0)], nice=False))
    tooltip = [alt.Tooltip("group:N", title="Group"), alt.Tooltip("value:Q", title=title, format="$,.2f"), alt.Tooltip("trades:Q", title="Closed trades")]
    base = alt.Chart(data).encode(y=y, x=x, tooltip=tooltip)
    bars = base.mark_bar(size=20, cornerRadiusEnd=4).encode(color=alt.condition("datum.value < 0", alt.value(c["loss"]), alt.value(c["series"])))
    text = [base.transform_filter(f"datum.value {op} 0").mark_text(align=a, dx=dx, color=c["strong"], fontSize=12).encode(text=alt.Text("value:Q", format="$,.0f"))
            for op, a, dx in ((">=", "left", 5), ("<", "right", -5))]
    return _finish(alt.layer(bars, *text), max(70, 38 * len(data) + 40))
