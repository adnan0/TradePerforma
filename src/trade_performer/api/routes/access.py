"""What every address of the API needs: the application, and a session that exists."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request

from trade_performer.api.present import Presenter
from trade_performer.bootstrap import App


def _app(request: Request) -> App:
    return request.app.state.app


TheApp = Annotated[App, Depends(_app)]


def _presenter(app: TheApp) -> Presenter:
    return Presenter(app.settings.app_timezone, datetime.now(UTC))


def _session(session_id: UUID, app: TheApp) -> UUID:
    return app.sessions.get(session_id).session_id


Words = Annotated[Presenter, Depends(_presenter)]
SessionId = Annotated[UUID, Depends(_session)]
