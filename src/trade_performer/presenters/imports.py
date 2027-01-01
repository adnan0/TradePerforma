"""Files, FIX logs, and what came of their import, in words."""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from trade_performer.application.use_cases.blotter import BlotterRow
from trade_performer.application.use_cases.import_fix import FixImportResult
from trade_performer.application.use_cases.run_analysis import TradeCheck
from trade_performer.domain.enums import FixStatus
from trade_performer.domain.models import FieldError

from .words import counted, sentence, typeset

IMPORT_STATUS = {"COMPLETED": "Imported", "NOTHING_ACCEPTED": "No usable rows", "FAILED": "Failed, nothing stored"}
# What the columns of a file are called on screen, where that is not simply the name of the field
FIELD_TEXT = {"executed_at": "Time of the fill", "entry_at": "Entry time", "exit_at": "Exit time", "order_id": "Order ID", "exec_id": "Execution ID", "strategy_id": "Strategy",
              "execution_type": "Execution", "planned_stop_price": "Planned stop", "planned_target_price": "Planned target"}
FIX_VERSIONS = {"FIX42": "FIX 4.2", "FIX44": "FIX 4.4", "FIX50": "FIX 5.0", "FIX50SP1": "FIX 5.0 SP1", "FIX50SP2": "FIX 5.0 SP2"}
SENT_TWICE = {FixStatus.DUPLICATE, FixStatus.REPLAY}
# A message that brought nothing: what is the matter with it, and why it is not used
NOT_USED = {
    FixStatus.BAD_CHECKSUM: ("with a wrong checksum", "Changed or cut off on the way."),
    FixStatus.BAD_LENGTH: ("with a wrong length", "Changed or cut off on the way."),
    FixStatus.BAD_FRAMING: ("without the form of a FIX message", "The first or the last tags are missing."),
    FixStatus.INCOMPLETE: ("with missing information", "The list of messages says what is missing."),
    FixStatus.UNSUPPORTED_VERSION: ("in another FIX version", "FIX 4.2, 4.4, and 5.0 can be read."),
    FixStatus.UNSUPPORTED_TYPE: ("of another type", "Kept, but only orders and execution reports are used."),
    FixStatus.DUPLICATE: ("that the log has twice", "Counted once."),
    FixStatus.REPLAY: ("sent again", "Counted once."),
}


def field_text(name: str) -> str:
    return FIELD_TEXT.get(name) or sentence(name)


def rejected_title(e: FieldError) -> str:
    """The field and what stood in it, for example `Quantity: −5`."""
    return f"{field_text(e.field)}: {typeset(e.original) or 'empty'}"


def rejected_text(e: FieldError) -> str:
    """The reason, with the name of the field as it is on screen."""
    start, name = f"{e.field} ", field_text(e.field)
    return f"{name + e.reason[len(start) - 1:] if e.reason.startswith(start) else e.reason}."


def log_summary(r: FixImportResult) -> str:
    """For example `442 messages in FIX 4.4 make 25 orders.`"""
    versions = [text for code, text in FIX_VERSIONS.items() if any(m.version == code for m in r.messages)]
    return f"{counted(len(r.messages), 'message')}{f' in {" and ".join(versions)}' if versions else ''} {'makes' if len(r.messages) == 1 else 'make'} {counted(len(r.orders), 'order')}."


def rejected_messages(r: FixImportResult) -> int:
    n = r.status_counts
    return len(r.messages) - n[FixStatus.VALID] - n[FixStatus.UNSUPPORTED_TYPE] - sum(n[x] for x in SENT_TWICE)


def not_used(r: FixImportResult) -> list[tuple[FixStatus, str, str]]:
    """For each kind of message that brought nothing: what it is, and what that means."""
    found = Counter(m.status for m in r.messages)
    return [(status, f"{counted(found[status], 'message')} {what}.", why) for status, (what, why) in NOT_USED.items() if found[status]]


def new_trades_text(new: Sequence[tuple[BlotterRow, TradeCheck]]) -> str:
    """After an import: how many of its trades have findings."""
    flagged = sum(bool(c.findings) for _, c in new)
    return f"{counted(len(new))} analysed. " + (f"{flagged:,} {'has' if flagged == 1 else 'have'} findings." if flagged else "Nothing unusual was found.")


def missing_prices_text(new: Sequence[tuple[BlotterRow, TradeCheck]]) -> str:
    missing = sum(not c.has_prices for _, c in new)
    return f"Market prices are missing for {counted(missing)}, so only a part of the rules could be applied there." if missing else ""
