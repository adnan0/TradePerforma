"""Helpers shared by the pages."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import streamlit as st
from streamlit.errors import StreamlitAPIException

from trade_performer.application.errors import AppError, DataUnavailable
from trade_performer.application.use_cases.read_run import trade_runs
from trade_performer.bootstrap import App, build
from trade_performer.infrastructure.config.settings import get_settings
from trade_performer.infrastructure.persistence import repository as repo

LOCAL_USER = "Local user"
DISCLAIMER = "TRADE PERFORMER analyses completed trades in US equities. It does not place orders, predict prices, or give investment advice."
# Names on screen for stored values. Names that users choose, such as strategies and brokers, are shown as they are.
TALL_ROW = 64           # A long text in a table continues on the next line only when a row is higher than 4 rem, which is 60 pixels with the font size in .streamlit/config.toml
VALUE_TEXT = {
    "PRE": "Pre-market", "REGULAR_OPENING": "Opening", "REGULAR_MIDDAY": "Midday", "REGULAR_CLOSING": "Closing", "POST": "After hours", "OVERNIGHT": "Overnight",
    "PEAK": "Peak hours", "OFF_PEAK": "Off-peak hours", "BULLISH": "Bullish", "BEARISH": "Bearish", "NEUTRAL": "Neutral", "UNAVAILABLE": "Not available",
    "ALGO": "Algorithmic", "MANUAL": "Manual", "MIXED": "Partly algorithmic", "UNKNOWN": "Not recorded", "LONG": "Long", "SHORT": "Short", "INFO": "Info", "WARNING": "Review",
    "COUNTER_REGIME": "Against the market trend", "LOW_RISK_REWARD": "Low risk/reward", "RULE_VIOLATION": "Rule violation", "ANOMALOUS_RESULT": "Unusual result",
    "REPEATED_COUNTER_TREND": "Repeated counter-trend trades", "PREMATURE_EXIT": "Early exit", "FALSE_SIGNAL_PATTERN": "False signal pattern", "POSSIBLE_DRIFT": "Possible strategy drift",
    "OFF_MARKET_PRICE": "Off-market price", "HIGH_SLIPPAGE": "High slippage", "NO_OPENING_TRADE": "No opening trade",
}
WARNING_TEXT = {
    "LOW_SAMPLE": "few trades, so this may change with more data",
    "MISSING_FEES": "gross of fees because some fees are unknown",
    "PARTIAL_COVERAGE": "not available for every trade",
    "PRICE_OUTSIDE_FEED_RANGE": "one or more fills were slightly outside the feed's price range",
    "NO_VOLUME": "the source has no volume",
    "WITHIN_NORMAL": "within the normal range",
    "ABOVE_NORMAL": "above the normal range",
    "BELOW_NORMAL": "better than the normal range",
    "FIXED_SCALE": "no normal range is known for some orders, so they are scored on a fixed scale up to 25 bps",
}


@st.cache_resource(show_spinner="Starting…")
def get_app() -> App:
    return build(get_settings())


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


def value_text(value: str | None) -> str:
    """A stored value in words. `ORB-1 / BULLISH` keeps its first part."""
    first, mark, last = (value or "").rpartition(" / ")
    return first + mark + VALUE_TEXT.get(last, last)


def sentence(code: str) -> str:
    return code.replace("_", " ").capitalize()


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


def forget_choices() -> None:
    """What was chosen in one session means nothing in another one."""
    for key in ("run_id", "conversation_id", "preview", "blotter_open"):
        st.session_state.pop(key, None)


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
    runs = {r.run_id: r for r in trade_runs(app.db, session_id)}
    if not runs:
        return None

    def label(run_id: UUID) -> str:
        r = runs[run_id]
        f = r.parameters["filters"]
        period = f" · {f.get('start', 'start')} to {f.get('end', 'end')}" if f.get("start") or f.get("end") else ""
        other = f" · {counted(len(f['trades']))}" if f.get("trades") else " · filtered" if set(f) - {"start", "end"} else ""
        return f"{local_time(r.started_at, '%Y-%m-%d %H:%M:%S')}{period}{other}"

    ids, current = list(runs), st.session_state.get("run_id")
    st.session_state.run_id = st.sidebar.selectbox("Analysis run", ids, index=ids.index(current) if current in runs else 0, format_func=label)
    return st.session_state.run_id


def counted(n: int, word: str = "trade") -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def usd(value: Decimal | None, signed: bool = False) -> str:
    return "N/A" if value is None else f"{'-' if value < 0 else '+' if signed and value > 0 else ''}${abs(value):,.2f}"


def price_text(value: Decimal | None) -> str:
    """A price with two to four decimals, as many as it needs."""
    if value is None:
        return "N/A"
    text = f"{value:,.4f}"
    return "$" + text[:-2] + text[-2:].rstrip("0")


def number_text(value: Decimal) -> str:
    """A quantity without zeros at its end."""
    text = f"{value:,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def duration(minutes: float) -> str:
    """The two largest units, for example `2 h 5 min`."""
    seconds = round(minutes * 60)
    parts = [(seconds // 86400, "d"), (seconds // 3600 % 24, "h"), (seconds // 60 % 60, "min"), (seconds % 60, "s")]
    first = next((i for i, (n, _) in enumerate(parts) if n), 3)
    return " ".join(f"{n} {unit}" for n, unit in parts[first:first + 2] if n) or "0 s"


def format_value(m, signed: bool = False) -> str:
    if m is None or m.value is None:
        return "N/A"
    if m.unit == "USD":
        return usd(m.value, signed)
    return {"%": f"{m.value:.1f}%", "count": f"{m.value:.0f}", "ratio": f"{m.value:.2f}", "bps": f"{m.value:.2f} bps"}.get(m.unit, f"{m.value:.1f}")


# What each figure means (SRS Section 8.4)
MEANING = {
    "total_pnl": "Sum of the P&L of all closed trades.",
    "win_rate": "Profitable trades ÷ all closed trades.",
    "expectancy_per_trade": "Average P&L of one trade: win rate × average win − loss rate × average loss.",
    "payoff_ratio": "Average win ÷ average loss. Above 1 means wins are larger than losses.",
    "max_drawdown": "Largest fall of the cumulative P&L below its earlier peak.",
    "efficiency_score": "Average of entry timing, exit timing, and slippage scores, from 0 to 100. 100 is best.",
    "arrival_slippage_bps": "Average fill price compared with the market price just before the order. 1 bp is 0.01%. A positive number is a cost.",
    "entry_timing_score": "Where the entry price lies between the best (100) and worst (0) price within 30 minutes before and after the fill.",
    "exit_timing_score": "Where the exit price lies between the best (100) and worst (0) price within 30 minutes before and after the fill.",
    "regime_alignment_rate": "Trades in the direction of the daily trend ÷ trades on days with a clear trend.",
    "price_improvement_bps": "How much better the fill was than the limit price. 1 bp is 0.01%.",
    "planned_risk_reward": "Distance from the entry price to the planned target ÷ distance to the planned stop.",
    "expected_cost_bps": "What an order like this usually costs, from the price, the trading volume, and the daily price range of the stock, the order value, the order type, the broker if "
                         "known, and the time of day.",
    "slippage_range_bps": "9 of 10 ordinary fills lie in this range. It is wider when the price moves more, for example just after the open.",
}


def explain(m) -> str:
    """Sample size and warnings for a metric, in words."""
    if m is None:
        return "Not calculated in this run"
    notes = [WARNING_TEXT.get(w, w) for w in m.warnings]
    if m.value is None:
        return "Not available. " + ("; ".join(notes) if m.trade_id else "The data needed for it is missing.")
    base = counted(m.sample_size) if m.unit != "count" else ""
    return ". ".join(x for x in (base, "; ".join(notes)) if x).capitalize()


def metric_card(column, label: str, view, name: str, series: list[float] | None = None) -> None:
    """One figure with its number of trades. The help text says what it means and what limits it."""
    m = view.metric(name)
    with column.container(border=True, height="stretch", gap=None):
        st.metric(label, format_value(m), help=f"{MEANING[name]} {explain(m)}.", chart_data=series, chart_type="area")
        if m is None or m.value is None:
            st.caption("Data not available")
        elif m.sample_size and m.unit != "count":
            st.caption(counted(m.sample_size))
