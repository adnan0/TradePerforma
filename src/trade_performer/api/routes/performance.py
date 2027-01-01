"""An analysis: what it can be limited to, start one, and read one with everything that its page shows."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from trade_performer.api import schemas as out
from trade_performer.api.present_performance import choices_of, match_of, performance_of

from .access import SessionId, TheApp, Words

router = APIRouter(prefix="/sessions/{session_id}/runs")


@router.get("/choices")
def choices(session_id: SessionId, app: TheApp) -> out.AnalysisChoices:
    return choices_of(app.performance.choices(session_id))


@router.post("/check")
def check(session_id: SessionId, chosen: out.AnalysisSelection, app: TheApp) -> out.AnalysisMatch:
    return match_of(app.performance.matching(session_id, chosen.as_selection()))


@router.post("", status_code=201)
def start(session_id: SessionId, wanted: out.NewRun, app: TheApp) -> out.SavedRun:
    if wanted.selection:
        return out.SavedRun(id=app.performance.start(session_id, wanted.selection.as_selection()))
    return out.SavedRun(id=app.desk.analyse(session_id, wanted.trades))


@router.get("/{run_id}")
def performance(session_id: SessionId, run_id: UUID, app: TheApp, words: Words) -> out.PerformanceAnswer:
    return performance_of(app.performance.open(session_id, run_id), words)
