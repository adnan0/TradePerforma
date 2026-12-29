"""Write FIX 4.4 messages, so that a trade ticket is kept in the same form as the log of a broker."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from .fix_parser import SOH


def is_safe(text: str) -> bool:
    """Control characters separate the fields, and logs often show them as `|`. Inside a value, either one could add tags of its own."""
    return text.isprintable() and "|" not in text


def fix_value(value: object) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y%m%d-%H:%M:%S.") + f"{value.microsecond // 1000:03d}"
    if isinstance(value, Decimal):
        text = f"{value:f}"
        return text.rstrip("0").rstrip(".") if "." in text else text
    text = str(value)
    if not is_safe(text):
        raise ValueError("A FIX value cannot contain control characters or '|'")
    return text


def fix_message(*fields: tuple[int, object]) -> str:
    """The fields from MsgType (35) onwards, without those that have no value. BeginString, BodyLength, and CheckSum are added."""
    body = "".join(f"{tag}={fix_value(value)}{SOH}" for tag, value in fields if value not in (None, ""))
    head = f"8=FIX.4.4{SOH}9={len(body.encode())}{SOH}{body}"
    return f"{head}10={sum(head.encode()) % 256:03d}{SOH}"
