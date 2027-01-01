"""Extract PDF text with page numbers (TIP Section 6.6)."""
from __future__ import annotations

import re
import unicodedata

import pymupdf

from trade_performer.application.ports.files import PdfText


def clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "").replace("\x00", "")
    return re.sub(r"(?<=[a-z])-\n(?=[a-z])", "", text)          # Join words split at a line end


def extract(content: bytes) -> PdfText:
    """The adapter for the port `PdfReader`."""
    warnings = []
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        if doc.needs_pass:
            raise ValueError("The PDF needs a password.")
        pages = [clean(page.get_text(sort=False)) for page in doc]
    empty = [i for i, p in enumerate(pages, 1) if len(p.strip()) < 50]
    if len(empty) == len(pages):
        raise ValueError("No text could be read. The PDF may contain only scanned images.")
    if empty:
        warnings.append(f"EMPTY_PAGES: {', '.join(map(str, empty))}")
    return PdfText(pages, warnings)
