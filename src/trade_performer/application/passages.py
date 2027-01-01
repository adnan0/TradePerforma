"""Split the text of a paper into overlapping passages (TIP Section 6.6)."""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from .ports.research import Chunk

CHUNK_TOKENS, OVERLAP_TOKENS = 500, 75
NAMED = r"abstract|introduction|conclusions?|references|bibliography|appendix(?: [A-Z0-9])?|acknowledge?ments?|data|methodology|results|discussion"
HEADING = re.compile(rf"^(?:(?:\d{{1,2}}|[IVX]{{1,4}})(?:\.\d{{1,2}})*\.?\s+[A-Z][A-Za-z][^.!?;=]{{2,80}}|(?:{NAMED})\s*[.:]?)$", re.IGNORECASE)
NUMBERED_START = re.compile(r"^(?:\d{1,2}|[IVX]{1,4})(?:\.\d{1,2})*\.?\s+[A-Z]")
SKIPPED = re.compile(r"^(?:[\dIVX.]*\s*)?(references|bibliography)\b", re.IGNORECASE)


def _is_heading(line: str) -> bool:
    if len(line) > 90 or not HEADING.match(line):
        return False
    return not line[0].isdigit() or bool(NUMBERED_START.match(line))


def chunk_pages(pages: Sequence[str], token_counts: Callable[[Sequence[str]], list[int]], size: int = CHUNK_TOKENS,
                overlap: int = OVERLAP_TOKENS) -> list[Chunk]:
    """Chunks never cross a section heading. Reference lists are left out because they match any topic."""
    sections: list[tuple[str, list[tuple[str, int]]]] = [("Front matter", [])]
    for number, page in enumerate(pages, 1):
        for line in (re.sub(r"\s+", " ", x).strip() for x in page.splitlines()):
            if _is_heading(line):
                sections.append((line.rstrip(".:"), []))
            sections[-1][1].extend((w, number) for w in line.split())
    # A heading with almost no text under it is usually a table row or a page header, so join it to the section before it.
    merged: list[tuple[str, list[tuple[str, int]]]] = []
    for name, words in sections:
        if merged and len(words) < 40 and not SKIPPED.match(name):
            merged[-1][1].extend(words)
        else:
            merged.append((name, list(words)))
    chunks: list[Chunk] = []
    for name, words in merged:
        if SKIPPED.match(name) or not words:
            continue
        counts = token_counts([w for w, _ in words])
        start = 0
        while start < len(words):
            end, total = start, 0
            while end < len(words) and (total + counts[end] <= size or end == start):
                total += counts[end]
                end += 1
            part = words[start:end]
            chunks.append(Chunk(len(chunks), name, part[0][1], part[-1][1], " ".join(w for w, _ in part), total))
            if end == len(words):
                break
            back, kept = end, 0
            while back - 1 > start and kept + counts[back - 1] <= overlap:
                back -= 1
                kept += counts[back]
            start = back
    return chunks
