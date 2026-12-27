"""One notation for symbols. Share classes are written with a dot: BRK.B, whatever the source uses (FR-NORM-003)."""
import re


def canonical_symbol(text: str) -> str:
    return re.sub(r"\s*[/\-. ]\s*", ".", text.strip().upper())
