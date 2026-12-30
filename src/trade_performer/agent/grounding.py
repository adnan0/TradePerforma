"""Check that every number and citation in a draft answer comes from this question's tool results (TIP Section 6.7)."""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from typing import Any

from .state import ToolResult

CITATION = re.compile(r"\[(S\d+)\]")
NUMBER = re.compile(r"(?<![A-Za-z0-9_.\-/])[-−–+]?\$?\d[\d,]*(?:\.\d+)?(?![A-Za-z0-9_]*[A-Za-z]\d)")
TIME = re.compile(r"(?<![\d:.])([01]?\d|2[0-3]):([0-5]\d)(?:\s*([ap])\.?\s?m\b\.?)?", re.IGNORECASE)
LIST_MARKER = re.compile(r"(?m)^\s*\d+[.)]\s+")
WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
WORD_NUMBER = re.compile(rf"\b({'|'.join(list(WORDS)[2:])})\b", re.IGNORECASE)


def _decimals(text: str) -> Iterable[Decimal]:
    for m in NUMBER.findall(text):
        yield Decimal(m.replace("−", "-").replace("–", "-").replace("$", "").replace(",", "").lstrip("+"))


def _minute(time: re.Match) -> int:
    """The minute of the day, so that 3:50 p.m. and 15:50 are the same time."""
    hour, minute, half = int(time[1]), int(time[2]), (time[3] or "").lower()
    return (hour % 12 + 12 * (half == "p") if half else hour) * 60 + minute


def known_numbers(values: Any) -> set[Decimal]:
    """Every number inside a tool result, including those within text such as dates, research passages, and number words ("ten brokers")."""
    found: set[Decimal] = set()
    if isinstance(values, dict):
        for k, v in values.items():
            found |= known_numbers(k) | known_numbers(v)
    elif isinstance(values, (list, tuple, set)):
        for v in values:
            found |= known_numbers(v)
    elif isinstance(values, bool) or values is None:
        pass
    elif isinstance(values, (int, float, Decimal)):
        found.add(Decimal(str(values)))
    else:
        text = str(values)
        found |= set(_decimals(text)) | {Decimal(x) for x in re.findall(r"\d+(?:\.\d+)?", text)} | {Decimal(WORDS[w.lower()]) for w in WORD_NUMBER.findall(text)}
    return found


def _matches(shown: Decimal, known: set[Decimal]) -> bool:
    """True when `shown` equals a known value at the number of decimals shown. A sign may be put into words ("a loss of 82.50")."""
    step = Decimal(1).scaleb(shown.as_tuple().exponent)
    for value in known:
        if abs(abs(value) - abs(shown)) > step:
            continue
        if shown < 0 <= value:
            continue
        if any(abs(value).quantize(step, rounding=r) == abs(shown) for r in (ROUND_HALF_UP, ROUND_HALF_EVEN)):
            return True
    return False


def check(draft: str, question: str, results: Iterable[ToolResult], citations: Iterable[dict[str, Any]]) -> list[str]:
    """Return the problems found; an empty list means the draft is grounded."""
    results = [r for r in results if r.ok]
    known = known_numbers(question) | known_numbers([r.data for r in results]) | known_numbers([r.arguments for r in results])
    problems = []
    allowed = {c["id"] for c in citations}
    for cited in dict.fromkeys(CITATION.findall(draft)):
        if cited not in allowed:
            problems.append(f"Citation [{cited}] does not refer to a passage retrieved for this question.")
    times = {_minute(x) for x in TIME.finditer(json.dumps([question, [(r.arguments, r.data) for r in results]], default=str))}
    text = TIME.sub(lambda x: " " if _minute(x) in times else x[0], LIST_MARKER.sub("", CITATION.sub("", draft)))
    shown = list(_decimals(text)) + [Decimal(WORDS[w.lower()]) for w in WORD_NUMBER.findall(text)]
    for number in dict.fromkeys(shown):
        if not _matches(number, known):
            problems.append(f"The number {number} does not appear in any tool result.")
    return problems
