"""All trades of a session, and one of them with its analysis."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from trade_performer.api import schemas as out

from .access import SessionId, TheApp, Words

router = APIRouter(prefix="/sessions/{session_id}")


@router.get("/blotter")
def blotter(session_id: SessionId, app: TheApp, words: Words) -> out.BlotterAnswer:
    return words.blotter(app.desk.view(session_id))


@router.get("/trades/{key}")
def trade(session_id: SessionId, key: UUID, app: TheApp, words: Words) -> out.TradeAnswer:
    return words.trade(app.desk.open(session_id, str(key)))


@router.get("/trades/{key}/records")
def records(session_id: SessionId, key: UUID, app: TheApp, words: Words) -> list[out.RecordAnswer]:
    return [words.record(x) for x in app.desk.records(session_id, str(key))]
