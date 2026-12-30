"""Charts for the pages. Colours are the validated default set: blue for the series, and blue and red for gains and losses."""
from __future__ import annotations

import math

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


def cost_ranges(data: pd.DataFrame) -> alt.LayerChart:
    """Slippage beside what is normal for the same orders, one row for each group. Band: where 9 of 10 ordinary fills lie. Line: expected cost. Dot: slippage.
    The words beside a row say the same as the colour of its dot. One row alone has only its value, above the dot, because the page says the rest."""
    c, one = chart_colors(), len(data) == 1
    y = alt.Y("group:N", title=None, sort=list(data["group"]), axis=None if one else alt.Axis(ticks=False, domain=False, labelLimit=220))
    low, high = min(0, data["low"].min(), data["slippage"].min()), max(0, data["high"].max(), data["slippage"].max())
    width = high - low or 1
    data = data.assign(end=data[["high", "slippage"]].max(axis=1))
    scale = alt.Scale(domain=[low - width * 0.06, high + width * (0.06 if one else 0.55)], nice=False)      # Room for the words on the right
    axis = alt.Axis(tickCount=5, labelExpr="datum.label + ' bps'")
    tooltip = [*([] if one else [alt.Tooltip("group:N", title="Group")]), alt.Tooltip("slippage:Q", title="Slippage (bps)", format=".2f"),
               alt.Tooltip("expected:Q", title="Expected cost (bps)", format=".2f"), alt.Tooltip("low:Q", title="Normal from (bps)", format=".2f"),
               alt.Tooltip("high:Q", title="Normal to (bps)", format=".2f"), alt.Tooltip("trades:Q", title="Closed trades")]
    base = alt.Chart(data).encode(y=y, tooltip=tooltip)

    def at(column: str) -> alt.X:
        return alt.X(f"{column}:Q", title=None, scale=scale, axis=axis)
    zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color=c["text"], strokeWidth=1, opacity=0.5).encode(x=alt.X("x:Q", scale=scale, title=None, axis=axis))
    band = base.mark_bar(size=18, cornerRadius=4, color=c["series"], opacity=0.18).encode(x=at("low"), x2="high:Q")
    expected = base.mark_tick(size=18, thickness=2, color=c["text"], opacity=1).encode(x=at("expected"))
    dot = base.mark_point(filled=True, size=150, stroke=c["surface"], strokeWidth=2, opacity=1).encode(
        x=at("slippage"), color=alt.condition("datum.above", alt.value(c["loss"]), alt.value(c["series"])))
    words = (base.mark_text(dy=-19, color=c["strong"], fontSize=12).encode(x=at("slippage"), text="words:N") if one else
             base.mark_text(align="left", dx=14, color=c["strong"], fontSize=12).encode(x=at("end"), text="words:N"))
    return _finish(alt.layer(zero, band, expected, dot, words), 88 if one else max(70, 38 * len(data) + 40))         # Rows as high as in group_bars, which stands beside it


def price_path(bars: pd.DataFrame, fills: pd.DataFrame, height: int = 210) -> alt.LayerChart:
    """One-minute prices of one day with the fills of a trade. A triangle that points up is a buy, one that points down is a sell, and each has its name.
    The time is given in minutes after midnight, because a chart would otherwise move it to the time zone of the browser."""
    c = chart_colors()
    start, end = float(min(bars["minute"].min(), fills["minute"].min())), float(max(bars["minute"].max(), fills["minute"].max()))
    step = next((n for n in (5, 10, 15, 30, 60, 120) if (end - start) / n <= 6), 240)
    x = alt.X("minute:Q", title=None, scale=alt.Scale(domain=[start, end], nice=False), axis=alt.Axis(
        grid=False, values=list(range(math.ceil(start / step) * step, int(end) + 1, step)),
        labelExpr="floor(datum.value / 60) + ':' + format(datum.value % 60, '02d')"))
    low, high = min(bars["low"].min(), fills["price"].min()), max(bars["high"].max(), fills["price"].max())
    pad = (high - low) * 0.14 or 0.01                  # Room for the names of the fills
    y = alt.Scale(domain=[low - pad, high + pad], nice=False, zero=False)
    axis = alt.Axis(format="$,.2f", tickCount=4)
    near = alt.selection_point(nearest=True, on="pointerover", encodings=["x"], empty=False, clear="pointerout")
    base = alt.Chart(bars).encode(x=x)
    band = base.mark_area(color=c["series"], opacity=0.14).encode(y=alt.Y("low:Q", title=None, scale=y, axis=axis), y2="high:Q")
    line = base.mark_line(color=c["series"], strokeWidth=2, strokeJoin="round", strokeCap="round").encode(y=alt.Y("close:Q", title=None, scale=y, axis=axis))
    rule = base.mark_rule(color=c["text"], strokeWidth=1).encode(
        opacity=alt.condition(near, alt.value(0.6), alt.value(0)),
        tooltip=[alt.Tooltip("time:N", title="Time"), *(alt.Tooltip(f"{k}:Q", title=k.capitalize(), format="$,.2f") for k in ("close", "high", "low"))]).add_params(near)
    layers = [band, line, rule]
    for side, shape, dy in (("Buy", "triangle-up", 22), ("Sell", "triangle-down", -18)):
        mine = alt.Chart(fills[fills["side"].str.startswith(side)]).encode(x=x, y=alt.Y("price:Q", title=None, scale=y, axis=axis))
        layers += [mine.mark_text(dy=dy, fontSize=12, stroke=c["surface"], strokeWidth=5, strokeJoin="round").encode(text="label:N"),       # Keeps the name readable on the line
                   mine.mark_point(shape=shape, filled=True, size=260, color=c["strong"], stroke=c["surface"], strokeWidth=2, opacity=1).encode(
                       tooltip=[alt.Tooltip("side:N", title="Side"), alt.Tooltip("time:N", title="Time"), alt.Tooltip("price:Q", title="Price", format="$,.4~f"),
                                alt.Tooltip("quantity:Q", title="Quantity", format=",")]),
                   mine.mark_text(dy=dy, color=c["strong"], fontSize=12).encode(text="label:N")]
    return _finish(alt.layer(*layers), height)
