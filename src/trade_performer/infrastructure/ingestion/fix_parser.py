"""Tokenise and validate raw FIX messages (SRS Section 5.3). Deterministic; no LLM is involved."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from trade_performer.domain.enums import FixStatus

SOH = "\x01"
SUPPORTED_TYPES = {"D", "G", "F", "8"}
FIXED_VERSIONS = {"FIX.4.2": "FIX42", "FIX.4.4": "FIX44"}
APPL_VERSIONS = {"4": "FIX42", "6": "FIX44", "7": "FIX50", "8": "FIX50SP1", "9": "FIX50SP2"}
SUPPORTED_APPL = {"7", "8", "9"}
_BEGIN = re.compile(r"(?=8=FIX)")
_TIME = re.compile(r"^(\d{8}-\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?$")


@dataclass(slots=True)
class FixMessage:
    sequence_no: int                            # Position in the source
    raw: str                                    # Exactly as supplied; never modified
    tags: dict[str, str] = field(default_factory=dict)
    version: str | None = None
    status: FixStatus = FixStatus.VALID
    reason: str = ""

    def get(self, tag: int) -> str | None:
        return self.tags.get(str(tag)) or None

    @property
    def msg_type(self) -> str | None:
        return self.get(35)

    @property
    def message_hash(self) -> str:
        return hashlib.sha256(self.raw.replace("|", SOH).encode()).hexdigest()

    @property
    def poss_dup(self) -> bool:
        return self.get(43) == "Y"

    @property
    def event_time(self) -> datetime | None:
        """TransactTime, or SendingTime when it is absent."""
        return parse_utc(self.get(60)) or parse_utc(self.get(52))


def parse_utc(text: str | None) -> datetime | None:
    m = _TIME.match(text or "")
    if not m:
        return None
    try:
        base = datetime.strptime(m[1], "%Y%m%d-%H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        return None
    return base.replace(microsecond=int((m[2] or "0")[:6].ljust(6, "0")))


def split_messages(text: str) -> list[str]:
    """Split pasted text or a log file into messages, ignoring any prefix a logger wrote before tag 8."""
    messages = []
    for line in re.split(r"[\r\n]+", text):
        starts = [m.start() for m in _BEGIN.finditer(line) if m.start() == 0 or line[m.start() - 1] in f"{SOH}| \t:>]"]
        if not starts:
            if line.strip():
                messages.append(line.strip())       # Kept and reported as malformed
            continue
        for a, b in zip(starts, starts[1:] + [len(line)]):
            messages.append(line[a:b].strip(" \t"))
    return messages


def parse_message(raw: str, sequence_no: int, default_appl_ver_id: str | None = None) -> FixMessage:
    msg = FixMessage(sequence_no, raw)

    def reject(status: FixStatus, reason: str) -> FixMessage:
        msg.status, msg.reason = status, reason
        return msg

    wire = raw if SOH in raw else raw.replace("|", SOH)
    if not wire.endswith(SOH):
        wire += SOH                                 # Some logs drop the final delimiter
    fields = []
    for part in wire[:-1].split(SOH):
        tag, eq, value = part.partition("=")
        if not eq or not tag.isdigit():
            return reject(FixStatus.BAD_FRAMING, f"'{part[:30]}' is not a tag=value pair")
        fields.append((tag, value))
    for tag, value in fields:
        msg.tags.setdefault(tag, value)             # Repeating groups keep the first value; the raw text keeps the rest
    if [t for t, _ in fields[:3]] != ["8", "9", "35"] or fields[-1][0] != "10":
        return reject(FixStatus.BAD_FRAMING, "Tags 8, 9, and 35 must come first and tag 10 last")

    body_start = wire.index(SOH, wire.index(f"{SOH}9=") + 1) + 1
    trailer = wire.rindex(f"{SOH}10=") + 1
    length = len(wire[body_start:trailer].encode())
    if fields[1][1] != str(length):
        return reject(FixStatus.BAD_LENGTH, f"BodyLength says {fields[1][1]} but the body has {length} bytes")
    checksum = f"{sum(wire[:trailer].encode()) % 256:03d}"
    if fields[-1][1] != checksum:
        return reject(FixStatus.BAD_CHECKSUM, f"CheckSum says {fields[-1][1]} but {checksum} was calculated")

    begin = fields[0][1]
    if begin == "FIXT.1.1":
        appl = msg.get(1128) or msg.get(1137) or default_appl_ver_id
        if appl not in SUPPORTED_APPL:
            return reject(FixStatus.UNSUPPORTED_VERSION, f"FIXT.1.1 needs ApplVerID 7, 8, or 9 (found {appl or 'none'})")
        msg.version = APPL_VERSIONS[appl]
    elif begin in FIXED_VERSIONS:
        msg.version = FIXED_VERSIONS[begin]
    else:
        return reject(FixStatus.UNSUPPORTED_VERSION, f"{begin} is not supported")
    if msg.msg_type not in SUPPORTED_TYPES:
        return reject(FixStatus.UNSUPPORTED_TYPE, f"Message type {msg.msg_type} is kept but not used")
    return msg


def parse_log(text: str, default_appl_ver_id: str | None = None) -> list[FixMessage]:
    return [parse_message(raw, i, default_appl_ver_id) for i, raw in enumerate(split_messages(text), 1)]
