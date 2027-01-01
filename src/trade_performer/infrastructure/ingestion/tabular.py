"""Read CSV and JSON into flat rows."""
from __future__ import annotations

import csv
import io
import json

from trade_performer.application.ports.files import SourceTable, UnsupportedFormat
from trade_performer.domain.enums import ImportProfile, SourceFormat


def read_table(content: bytes, source_format: SourceFormat) -> SourceTable:
    """The adapter for the port `TableReader`."""
    return read_csv(content) if source_format is SourceFormat.CSV else read_json(content)


def _decode(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UnsupportedFormat("The file is not UTF-8 text. Export it again as UTF-8.") from exc


def read_csv(content: bytes) -> SourceTable:
    text = _decode(content)
    if not text.strip():
        raise UnsupportedFormat("The file is empty.")
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    header = [h.strip() for h in next(reader)]
    if len([h for h in header if h]) < 2:
        raise UnsupportedFormat("The first line must contain column names separated by commas, semicolons, or tabs.")
    if len(set(header)) != len(header):
        raise UnsupportedFormat("Two columns have the same name. Rename one and try again.")
    rows = [(reader.line_num, {h: v for h, v in zip(header, r + [""] * (len(header) - len(r)))}) for r in reader if any(c.strip() for c in r)]
    if not rows:
        raise UnsupportedFormat("The file has column names but no rows.")
    return SourceTable(header, rows)


def read_json(content: bytes) -> SourceTable:
    """Accept an object with `records`, a list of flat records, or one flat record per line."""
    text = _decode(content).strip()
    if not text:
        raise UnsupportedFormat("The file is empty.")
    profile = tz = None
    try:
        data = json.loads(text, parse_float=str, parse_int=str)
        if isinstance(data, dict) and "records" in data:
            profile, tz = data.get("profile"), data.get("source_timezone")
            data = data["records"]
        elif isinstance(data, dict):
            data = [data]
    except json.JSONDecodeError:
        try:
            data = [json.loads(line, parse_float=str, parse_int=str) for line in text.splitlines() if line.strip()]
        except json.JSONDecodeError as exc:
            raise UnsupportedFormat(f"This is not valid JSON (line {exc.lineno}, column {exc.colno}).") from exc
    if not isinstance(data, list) or not data:
        raise UnsupportedFormat("The file has no records.")
    for i, record in enumerate(data, 1):
        if not isinstance(record, dict) or any(isinstance(v, (dict, list)) for v in record.values()):
            raise UnsupportedFormat(f"Record {i} is not a flat set of fields. Nested records are not supported.")
    if profile is not None and profile not in ImportProfile.__members__:
        raise UnsupportedFormat("profile must be EXECUTION or ROUND_TRIP.")
    columns = list(dict.fromkeys(k for r in data for k in r))
    rows = [(i, {c: "" if r.get(c) is None else str(r[c]) for c in columns}) for i, r in enumerate(data, 1)]
    return SourceTable(columns, rows, ImportProfile(profile) if profile else None, tz)
