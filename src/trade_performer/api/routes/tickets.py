"""Trades that are entered by hand."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from trade_performer.api import schemas as out

from .access import SessionId, TheApp, Words

router = APIRouter()


@router.post("/tickets/check")
def check(entry: out.TicketEntry, app: TheApp, words: Words) -> out.TicketCheck:
    """What has to be corrected, and the FIX messages as far as the ticket is filled in. Nothing is stored."""
    ticket = entry.as_ticket()
    return out.TicketCheck(problems=app.tickets.check(ticket), messages=words.messages(app.tickets.draft(ticket)))


@router.post("/sessions/{session_id}/tickets", status_code=201)
def save(session_id: SessionId, entry: out.SaveTicket, app: TheApp) -> out.SavedTicket:
    return out.SavedTicket(key=str(app.tickets.save(session_id, entry.ticket.as_ticket(), confirm_repeat=entry.confirm_repeat)))


@router.delete("/sessions/{session_id}/tickets/{import_id}", status_code=204)
def delete(session_id: SessionId, import_id: UUID, app: TheApp) -> None:
    app.tickets.delete(session_id, import_id)
