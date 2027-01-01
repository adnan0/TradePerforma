"""Helpers shared by the pages."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from uuid import UUID

import streamlit as st
from streamlit.errors import StreamlitAPIException

from trade_performer.application.errors import AppError, DataUnavailable
from trade_performer.application.use_cases.sessions import LOCAL_USER
from trade_performer.bootstrap import App, start
from trade_performer.presenters import words
from trade_performer.presenters.trades import run_label
from trade_performer.presenters.words import (
    DISCLAIMER,
    MEANING,
    VALUE_TEXT,
    WARNING_TEXT,
    counted,
    duration,
    explain,
    format_value,
    number_text,
    price_text,
    sentence,
    usd,
    value_text,
)

__all__ = ["DISCLAIMER", "LOCAL_USER", "MEANING", "VALUE_TEXT", "WARNING_TEXT", "counted", "duration", "explain", "format_value", "number_text", "price_text", "sentence", "usd", "value_text"]
TALL_ROW = 64           # A long text in a table continues on the next line only when a row is higher than 4 rem, which is 60 pixels with the font size in .streamlit/config.toml


@st.cache_resource(show_spinner="Starting…")
def get_app() -> App:
    return start()


def show_logo() -> None:
    """The mark works on both backgrounds. The name takes the text colour of the theme."""
    ink = "#e6eaf0" if st.context.theme.type == "dark" else "#151b23"
    mark = ('<rect width="28" height="28" rx="6" fill="#1f66c2"/><path d="M6 19.5l5-5.5 4 3.5 7-9" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" '
            'stroke-linejoin="round"/><circle cx="22" cy="8.5" r="2.2" fill="#fff"/>')
    st.logo(f'<svg xmlns="http://www.w3.org/2000/svg" width="212" height="28" viewBox="0 0 212 28">{mark}<text x="38" y="19.5" font-family="Segoe UI, Inter, sans-serif" '
            f'font-size="15.5" font-weight="700" letter-spacing=".6" fill="{ink}">TRADE PERFORMER</text></svg>',
            icon_image=f'<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 28 28">{mark}</svg>', size="large")


def page_header(title: str, text: str) -> None:
    st.title(title, anchor=False)
    st.caption(text)


def page_link(page: str, label: str, icon: str) -> None:
    """A link to another page. It is left out when that page is not in the menu, for example when a page is opened by itself in a test."""
    with suppress(StreamlitAPIException):
        st.page_link(page, label=label, icon=icon)


def source_link(source: str) -> str:
    return f"[Open source]({source})" if source.startswith("https://") else source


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
    return words.local_time(value, get_app().settings.app_timezone, fmt)


def forget_choices() -> None:
    """What was chosen in one session means nothing in another one."""
    for key in ("run_id", "conversation_id", "preview", "blotter_open"):
        st.session_state.pop(key, None)


def session_picker(app: App) -> UUID | None:
    """Sidebar control. The chosen session is kept while the user moves between pages."""
    sessions = {x.session_id: x for x in app.sessions.list()}
    if not sessions:
        return None
    current = st.session_state.get("session_id")
    ids = list(sessions)
    chosen = st.sidebar.selectbox("Session", ids, index=ids.index(current) if current in sessions else 0,
                                  format_func=lambda i: sessions[i].name + (" (simulated)" if sessions[i].is_practice else ""))
    if chosen != current:
        st.session_state.session_id = chosen
        forget_choices()
    return chosen


def require_session(app: App) -> UUID:
    session_id = session_picker(app)
    if session_id is None:
        st.info("Create a session first. A session keeps one set of trades and its results together.")
        page_link("app.py", "Go to Overview", ":material/arrow_forward:")
        st.stop()
    return session_id


def run_picker(app: App, session_id: UUID) -> UUID | None:
    runs = {r.run_id: r for r in app.runs.analyses(session_id)}
    if not runs:
        return None

    def label(run_id: UUID) -> str:
        return run_label(runs[run_id].started_at, runs[run_id].parameters["filters"], app.settings.app_timezone)

    ids, current = list(runs), st.session_state.get("run_id")
    st.session_state.run_id = st.sidebar.selectbox("Analysis run", ids, index=ids.index(current) if current in runs else 0, format_func=label)
    return st.session_state.run_id


def metric_card(column, label: str, view, name: str, series: list[float] | None = None) -> None:
    """One figure with its number of trades. The help text says what it means and what limits it."""
    m = view.metric(name)
    with column.container(border=True, height="stretch", gap=None):
        st.metric(label, format_value(m), help=f"{MEANING[name]} {explain(m)}.", chart_data=series, chart_type="area")
        if m is None or m.value is None:
            st.caption("Data not available")
        elif m.sample_size and m.unit != "count":
            st.caption(counted(m.sample_size))
