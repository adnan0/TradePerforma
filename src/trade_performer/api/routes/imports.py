"""Files with trades, and FIX logs. Nothing is kept between the steps: the website sends the file to read it, to check it, and to import it."""
from __future__ import annotations

from typing import Annotated
from uuid import UUID
from zoneinfo import available_timezones

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from trade_performer.api import schemas as out
from trade_performer.application.errors import InvalidEntry
from trade_performer.application.use_cases.import_trades import Preview
from trade_performer.bootstrap import App
from trade_performer.domain.enums import ImportProfile, SourceFormat
from trade_performer.domain.policies.validation import EXECUTION_FIELDS, OPTIONAL_FIELDS, ROUND_TRIP_FIELDS, RowRules
from trade_performer.presenters.imports import field_text

from .access import SessionId, TheApp, Words

router = APIRouter(prefix="/sessions/{session_id}/imports")
SentFile = Annotated[UploadFile, File()]
Entry = Annotated[str, Form(max_length=500_000)]                    # A form has only text, so the other entries come as JSON


def _read[T: out.Shape](shape: type[T], text: str) -> T:
    try:
        return shape.model_validate_json(text)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors(include_url=False, include_context=False, include_input=False)) from exc


def _name(file: UploadFile) -> str:
    return (file.filename or "file").replace("\\", "/").rsplit("/", 1)[-1][:200]


def _format(file: UploadFile) -> SourceFormat:
    return SourceFormat.JSON if _name(file).lower().endswith(".json") else SourceFormat.CSV


def _preview(app: App, session_id, file: UploadFile, rules: out.FileRules) -> Preview:
    if rules.time_zone and rules.time_zone not in available_timezones():
        raise InvalidEntry("This time zone is not known.")
    how = RowRules(rules.profile, rules.time_zone, rules.date_format or None, {}, rules.sell_may_open_short and rules.profile is ImportProfile.EXECUTION)
    return app.import_trades.preview(session_id, _name(file), file.file.read(), _format(file), {k: v for k, v in rules.mapping.items() if v}, how)


@router.post("/read")
def read(session_id: SessionId, file: SentFile, app: TheApp, profile: Annotated[ImportProfile | None, Form()] = None) -> out.FileAnswer:
    """The columns of a file, and which of them probably holds which value."""
    table = app.import_trades.read(file.file.read(), _format(file))
    found = app.import_trades.suggest(table, profile)
    required = EXECUTION_FIELDS if found.profile is ImportProfile.EXECUTION else ROUND_TRIP_FIELDS
    return out.FileAnswer(
        rows=len(table.rows), columns=table.columns, profile=found.profile, time_zone=table.source_timezone, first_rows=[row for _, row in table.rows[:5]],
        fields=[out.FieldOptions(name=x, label=field_text(x), required=x in required, column=found.mapping.get(x), options=found.ambiguous.get(x, []))
                for x in (*required, *(f for f in OPTIONAL_FIELDS if f not in required))])


@router.post("/check")
def check(session_id: SessionId, file: SentFile, rules: Entry, app: TheApp, words: Words) -> out.FileCheck:
    return words.file_check(_preview(app, session_id, file, _read(out.FileRules, rules)))


@router.post("", status_code=201)
def save(session_id: SessionId, file: SentFile, rules: Entry, choices: Entry, app: TheApp) -> out.ImportDone:
    """The file is checked again, because the session can have changed since."""
    chosen = _read(out.ImportChoices, choices)
    done = app.import_trades.commit(session_id, _preview(app, session_id, file, _read(out.FileRules, rules)), accept_candidates=set(chosen.accept_rows),
                                    confirm_repeat=chosen.confirm_repeat, is_synthetic=chosen.is_demo)
    return out.ImportDone(id=done.import_id, accepted=done.accepted, rejected=done.rejected, duplicates=done.duplicates)


@router.get("/{import_id}/findings")
def findings(session_id: SessionId, import_id: UUID, app: TheApp, words: Words) -> out.NewFindings:
    """Of the trades that this import brought or changed."""
    return words.new_findings(app.desk.view(session_id), import_id)


@router.post("/fix/check")
def check_fix(session_id: SessionId, file: SentFile, app: TheApp, words: Words) -> out.FixCheck:
    """Pasted messages are sent as a file as well."""
    return words.fix_check(app.import_fix.preview(session_id, file.file.read()))


@router.post("/fix", status_code=201)
def save_fix(session_id: SessionId, file: SentFile, choices: Entry, app: TheApp) -> out.FixDone:
    chosen = _read(out.ImportChoices, choices)
    done = app.import_fix.execute(session_id, _name(file), file.file.read(), confirm_repeat=chosen.confirm_repeat, is_synthetic=chosen.is_demo)
    return out.FixDone(id=done.import_id, messages=len(done.messages), fills=sum(len(o.active) for o in done.orders))
