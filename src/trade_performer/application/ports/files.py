"""Ports for the files that a user imports. The adapters are in `infrastructure/ingestion`."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from trade_performer.domain.enums import ImportProfile, SourceFormat


class UnsupportedFormat(ValueError):
    """The file is not one of the documented shapes. The message is safe to show to the user."""


@dataclass(slots=True)
class SourceTable:
    columns: list[str]
    rows: list[tuple[int, dict[str, str]]]          # (row number in the source, values)
    profile: ImportProfile | None = None            # Set only when a JSON file declares it
    source_timezone: str | None = None


@dataclass(frozen=True, slots=True)
class PdfText:
    pages: list[str]
    warnings: list[str]


type TableReader = Callable[[bytes, SourceFormat], SourceTable]         # A CSV or JSON file. Raises UnsupportedFormat
type PdfReader = Callable[[bytes], PdfText]                             # Raises ValueError or RuntimeError when there is no text to read
