"""Helpers shared by the pages."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

import streamlit as st

from trade_performer.application.errors import AppError, DataUnavailable
from trade_performer.application.use_cases.read_run import trade_runs
from trade_performer.bootstrap import App, build
from trade_performer.infrastructure.config.settings import get_settings
from trade_performer.infrastructure.persistence import repository as repo

LOCAL_USER = "Local user"
WARNING_TEXT = {
    "LOW_SAMPLE": "few trades, so this may change with more data",
    "MISSING_FEES": "gross of fees because some fees are unknown",
    "PARTIAL_COVERAGE": "not available for every trade",
    "PRICE_OUTSIDE_FEED_RANGE": "one or more fills were slightly outside the feed's price range",
    "NO_VOLUME": "the source has no volume",
}


@st.cache_resource(show_spinner="Starting…")
def get_app() -> App:
    return build(get_settings())


@contextmanager
def show_errors() -> Iterator[None]:
    """Turn typed errors into plain messages. Anything unexpected is left for Streamlit to report."""
    try:
        yield
    except DataUnavailable as exc:
        st.error(exc.message)
        for reason in exc.reasons:
            st.caption(reason)
    except AppError as exc:
        st.error(exc.message)


def local_time(value: datetime | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    return "" if value is None else value.astimezone(ZoneInfo(get_settings().app_timezone)).strftime(fmt)


def user_id(app: App) -> UUID:
    if "user_id" not in st.session_state:
        with app.db.session() as s:
            st.session_state.user_id = repo.ensure_user(s, LOCAL_USER, "MAINTAINER" if app.settings.is_maintainer else "USER").user_id
    return st.session_state.user_id


def session_picker(app: App) -> UUID | None:
    """Sidebar control. The chosen session is kept while the user moves between pages."""
    with app.db.session() as s:
        sessions = {x.session_id: x for x in repo.list_sessions(s, user_id(app))}
    if not sessions:
        return None
    current = st.session_state.get("session_id")
    ids = list(sessions)
    chosen = st.sidebar.selectbox("Session", ids, index=ids.index(current) if current in sessions else 0,
                                  format_func=lambda i: sessions[i].name + (" (practice)" if sessions[i].is_practice else ""))
    if chosen != current:
        st.session_state.session_id = chosen
        for key in ("run_id", "conversation_id", "preview"):
            st.session_state.pop(key, None)
    return chosen


def require_session(app: App) -> UUID:
    session_id = session_picker(app)
    if session_id is None:
        st.info("Create a session on the Home page first.")
        st.stop()
    return session_id


def run_picker(app: App, session_id: UUID) -> UUID | None:
    runs = {r.run_id: r for r in trade_runs(app.db, session_id)}
    if not runs:
        return None

    def label(run_id: UUID) -> str:
        r = runs[run_id]
        f = r.parameters["filters"]
        period = f" · {f.get('start', 'start')} to {f.get('end', 'end')}" if f.get("start") or f.get("end") else ""
        other = " · filtered" if set(f) - {"start", "end"} else ""
        return f"{local_time(r.started_at, '%Y-%m-%d %H:%M:%S')}{period}{other}"

    ids, current = list(runs), st.session_state.get("run_id")
    st.session_state.run_id = st.sidebar.selectbox("Analysis run", ids, index=ids.index(current) if current in runs else 0, format_func=label)
    return st.session_state.run_id


def format_value(m, signed: bool = False) -> str:
    if m is None or m.value is None:
        return "N/A"
    if m.unit == "USD":
        return f"{'-' if m.value < 0 else '+' if signed and m.value > 0 else ''}${abs(m.value):,.2f}"
    return {"%": f"{m.value:.1f}%", "count": f"{m.value:.0f}", "ratio": f"{m.value:.2f}", "bps": f"{m.value:.2f} bps"}.get(m.unit, f"{m.value:.1f}")


# What each figure means, in the words of SRS Section 8.4
MEANING = {
    "total_pnl": "Sum of the results of all closed trades.",
    "win_rate": "Trades with a gain ÷ all closed trades.",
    "expectancy_per_trade": "Average result of one trade: win rate × average win − loss rate × average loss.",
    "payoff_ratio": "Average win ÷ average loss. Above 1 means wins are larger than losses.",
    "max_drawdown": "Largest fall of the running total below its earlier peak.",
    "efficiency_score": "Average of entry timing, exit timing, and slippage scores, from 0 to 100. 100 is best.",
    "arrival_slippage_bps": "Average fill price compared with the market price just before the order. 1 bp is 0.01%. A positive number is a cost.",
    "entry_timing_score": "Where the entry price lies between the best (100) and worst (0) price within 30 minutes before and after the fill.",
    "exit_timing_score": "Where the exit price lies between the best (100) and worst (0) price within 30 minutes before and after the fill.",
    "regime_alignment_rate": "Trades in the direction of the daily trend ÷ trades on days with a clear trend.",
}


def explain(m) -> str:
    """Sample size and warnings for a metric, in words."""
    if m is None:
        return "Not calculated in this run"
    notes = [WARNING_TEXT.get(w, w) for w in m.warnings]
    if m.value is None:
        return "Not available. " + ("; ".join(notes) if m.trade_id else "The data needed for it is missing.")
    base = f"{m.sample_size} trades" if m.unit != "count" else ""
    return ". ".join(x for x in (base, "; ".join(notes)) if x).capitalize()
