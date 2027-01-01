"""The sessions, each one at a glance, and its stored analyses."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from trade_performer.api import schemas as out
from trade_performer.api.present import Presenter
from trade_performer.application.ports.sessions import SessionInfo
from trade_performer.presenters.trades import run_label

from .access import SessionId, TheApp, Words

router = APIRouter(prefix="/sessions")


def _view(x: SessionInfo, words: Presenter) -> out.SessionView:
    return out.SessionView(id=x.session_id, name=x.name, is_practice=x.is_practice, created_at=words.moment(x.created_at))


@router.get("")
def all_sessions(app: TheApp, words: Words) -> list[out.SessionView]:
    return [_view(x, words) for x in app.sessions.list()]


@router.post("", status_code=201)
def create(entry: out.NewSession, app: TheApp, words: Words) -> out.SessionView:
    return _view(app.sessions.create(entry.name, entry.is_practice), words)


@router.delete("/{session_id}", status_code=204)
def delete(session_id: SessionId, app: TheApp) -> None:
    app.sessions.delete(session_id)


@router.get("/{session_id}/overview")
def overview(session_id: SessionId, app: TheApp, words: Words, run: UUID | None = None) -> out.OverviewAnswer:
    return words.overview(app.overview.view(session_id, run))


@router.get("/{session_id}/runs")
def runs(session_id: SessionId, app: TheApp, words: Words) -> list[out.RunItem]:
    return [out.RunItem(id=x.run_id, started_at=words.moment(x.started_at), label=run_label(x.started_at, x.parameters["filters"], app.settings.app_timezone))
            for x in app.runs.analyses(session_id)]
