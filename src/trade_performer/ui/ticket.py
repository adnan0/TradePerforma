"""The trade ticket: a dialog that takes one trade and shows the FIX messages it is stored as."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import streamlit as st

from trade_performer.application.errors import RepeatImport
from trade_performer.application.use_cases.blotter import BlotterRow, explain_message, message_title
from trade_performer.application.use_cases.trade_ticket import LIMIT, MARKET, STOP, STOP_LIMIT, Leg, Ticket
from trade_performer.bootstrap import App
from trade_performer.domain import fix_tags as tags
from trade_performer.domain.algorithms import ALGORITHMS, Kind, Setting
from trade_performer.domain.enums import Direction, Side
from trade_performer.domain.models import Trade
from trade_performer.domain.services.trade_builder import open_position

from .common import show_errors

SIDES = {Side.BUY: "Buy", Side.SELL: "Sell", Side.SELL_SHORT: "Sell short"}
EARLIEST = datetime(1999, 1, 4)                         # The start of the exchange calendar


def tag_table(fields: list[dict[str, str]]) -> None:
    """The tags of a FIX message, or the columns of a file row. A coded value stands with its meaning, for example `1 (Buy)`."""
    rows = [{**{k: v for k, v in x.items() if k != "Meaning"}, "Value": f"{x['Value']} ({x['Meaning']})" if x.get("Meaning") else x["Value"]} for x in fields]
    st.dataframe(rows, hide_index=True, height="content", column_config={"Tag": st.column_config.TextColumn(width=50), "Name": st.column_config.TextColumn(width=130)})


def new_trade(app: App, session_id: UUID, rows: Sequence[BlotterRow], closes: Trade | None = None) -> None:
    """Open an empty ticket, or one that closes an open position."""
    _ticket(app, session_id, [r.fills[0].execution for r in rows], closes, f"TP{uuid4().hex[:12].upper()}")


@st.dialog("New trade", width="large", icon=":material/edit_note:", dismissible=False)      # A click beside the ticket would throw away what was typed
def _ticket(app: App, session_id: UUID, known, closes: Trade | None, reference: str) -> None:
    st.caption("Enter a trade that has already been executed. It is stored as FIX messages. No order is sent to a broker.")
    a, b, c = st.columns([2, 3, 2])
    symbol = a.text_input("Symbol", value=closes.symbol if closes else "", placeholder="AAPL")
    options = [Side.SELL if closes.direction is Direction.LONG else Side.BUY] if closes else list(SIDES)
    side = b.segmented_control("Side", options, default=options[0], required=True, format_func=SIDES.get)
    quantity = _number(c, "Quantity", 1.0, open_position(closes).open_quantity if closes else None)

    a, b = st.columns(2)
    broker = _name(a, "Broker", [e.broker for e in known], closes.broker if closes else None)
    strategy = _name(b, "Strategy", [e.strategy_id for e in known], closes.strategy_id if closes else None)

    st.subheader("Order" if closes or side is Side.SELL else "Opening order", anchor=False)
    entry = _order("entry")
    closed = not closes and side is not Side.SELL and st.toggle("The position is already closed")
    if closed:
        st.subheader("Closing order", anchor=False)
    leaving = _order("exit", entry.algorithm) if closed else None
    stop = target = None
    if not closes and side is not Side.SELL:
        a, b, _, _ = st.columns(4)
        stop, target = _number(a, "Planned stop", help="Needed only for the planned risk/reward"), _number(b, "Planned target")

    ticket = Ticket(symbol, side, quantity, entry, leaving, broker, strategy, stop, target, reference)
    problems = app.tickets.check(ticket)
    with st.expander("FIX messages", icon=":material/data_object:"):
        if problems:
            st.caption("Complete the ticket to see the messages that it is stored as.")
        else:
            messages = app.tickets.messages(ticket)
            for tab, raw in zip(st.tabs([f"{i}. {message_title(x).split(':')[0]}" for i, x in enumerate(messages, 1)]), messages):
                with tab:
                    tag_table(explain_message(raw))
    repeated = st.session_state.get("ticket_repeat") == ticket             # Any change to the ticket makes it another one
    if repeated:
        st.warning("The blotter already has a fill with the same symbol, side, quantity, price, time, and broker.")
    separate = repeated and st.checkbox("This is a separate fill. Save it as well.")
    with st.container(horizontal=True):
        save = st.button("Save trade", type="primary", disabled=repeated and not separate)
        if st.button("Cancel"):
            st.rerun()
    if save:
        if problems:
            st.error("The ticket is not complete:\n" + "\n".join(f"- {p}" for p in problems))
            return
        with show_errors():
            try:
                first = app.tickets.save(session_id, ticket, confirm_repeat=separate)
            except RepeatImport:
                st.session_state.ticket_repeat = ticket
                st.rerun(scope="fragment")
            st.session_state.blotter_open = str(first)
            st.session_state.blotter_filters = st.session_state.get("blotter_filters", 0) + 1       # An old filter could hide the new trade
            st.rerun()


def _order(name: str, like: str | None = None) -> Leg:
    """`like` is the algorithm of the opening order, with which the closing order starts."""
    algorithm, settings = _algorithm(name, like)
    a, b, c, d = st.columns(4)
    kind = a.selectbox("Order type", (MARKET, LIMIT, STOP, STOP_LIMIT), format_func=lambda x: tags.meaning("40", x), key=f"{name}_kind")
    limit = _number(b, "Limit price", disabled=kind not in (LIMIT, STOP_LIMIT), key=f"{name}_limit")
    stop = _number(c, "Stop price", disabled=kind not in (STOP, STOP_LIMIT), key=f"{name}_stop")
    ordered = _time(d, "Order time (optional)", f"{name}_ordered", "New York time. Without it, slippage cannot be measured.")
    a, b, c, d = st.columns(4)
    price = _number(a, "Fill price", key=f"{name}_price")
    filled = _time(b, "Fill time", f"{name}_filled", "New York time")
    fees = _number(c, "Fees in USD", key=f"{name}_fees", help="Leave this empty if you do not know the fees. The result is then shown gross.")
    exec_id = d.text_input("Execution ID (optional)", key=f"{name}_id", help="With the ID from your broker, the fill is not counted twice if you import the broker's log later.")
    return Leg(price, filled, kind, limit, stop, ordered, fees, exec_id, algorithm, settings)


def _algorithm(name: str, like: str | None) -> tuple[str | None, dict[str, object]]:
    """How the order was worked. Only the settings of the chosen algorithm are on the ticket. One that the next algorithm has as well keeps its value."""
    codes, (a, b, _) = list(ALGORITHMS), st.columns([2, 2, 3])
    execution = a.segmented_control("Execution", ["Manual", "Algorithmic"], default="Algorithmic" if like else "Manual", required=True, key=f"{name}_execution",
                                    help="Manual: a person decided on the trade. Algorithmic: a program decided on it or worked the order.")
    if execution == "Manual":
        return None, {}
    chosen = ALGORITHMS[b.selectbox("Algorithm", codes, index=codes.index(like) if like else 0, format_func=lambda x: ALGORITHMS[x].name, key=f"{name}_algorithm")]
    needed = next((s.label for s in chosen.settings if s.required), None)
    st.caption(f"{chosen.text} {f'{needed} is required, the other fields are optional.' if needed else 'All fields are optional.'}")
    columns = st.columns(2 if len(chosen.settings) == 2 else max(4, len(chosen.settings)), vertical_alignment="bottom")
    return chosen.code, {s.name: _setting(column, s, f"{name}_{s.name}") for column, s in zip(columns, chosen.settings)}


def _setting(slot, s: Setting, key: str) -> object:
    if s.kind is Kind.TIME:
        return slot.time_input(s.label, value=None, step=60, key=key, help=s.help)
    if s.kind is Kind.CHOICE:
        return slot.selectbox(s.label, s.choices, index=None, placeholder="Not recorded", key=key, help=s.help)
    if s.kind is Kind.TEXT:
        return slot.text_input(s.label, key=key, help=s.help).strip()
    return _number(slot, s.label, 1.0, key=key, help=s.help)


def _number(slot, label: str, step: float = 0.01, value: Decimal | None = None, **options) -> Decimal | None:
    number = slot.number_input(label, min_value=0.0, value=None if value is None else float(value), step=step, format="%g", **options)
    return None if number is None else Decimal(str(number))


def _time(slot, label: str, key: str, text: str) -> datetime | None:
    return slot.datetime_input(label, value=None, min_value=EARLIEST, step=1, key=key, help=text)


def _name(slot, label: str, known, chosen: str | None) -> str:
    """A plain text field. A list with suggestions would drop a typed name when the user leaves it with the Tab key."""
    names = sorted({x for x in known if x})
    text = slot.text_input(f"{label} (optional)", value=chosen or "", help="Fills belong to the same position only when symbol, broker, and strategy are the same."
                           + (f" In use: {', '.join(names[:12])}{', …' if len(names) > 12 else '.'}" if names else "")).strip()
    other = next((n for n in names if n.casefold() == text.casefold()), None)
    if other and text not in names:
        slot.caption(f"The blotter already has this name as {other}. Write it in the same way if you mean the same one.")
    return text
