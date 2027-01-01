"""What the website has to know before it can show a page."""
from __future__ import annotations

from fastapi import APIRouter

from trade_performer.api import schemas as out
from trade_performer.domain import fix_tags as tags
from trade_performer.domain.algorithms import ALGORITHMS
from trade_performer.domain.enums import Side
from trade_performer.presenters.trades import side_text
from trade_performer.presenters.words import DISCLAIMER

from .access import TheApp

router = APIRouter()


@router.get("/app")
def app_info(app: TheApp) -> out.AppInfo:
    s = app.settings
    return out.AppInfo(
        role="administrator" if s.is_maintainer else "user", time_zone=s.app_timezone, disclaimer=DISCLAIMER, upload_max_mb=s.upload_max_mb, historical_events=app.flags.is_enabled(),
        sides=[out.Choice(code=x.value, name=side_text(x)) for x in Side], order_types=[out.Choice(code=x, name=tags.meaning("40", x)) for x in "1234"],
        algorithms=[out.AlgorithmInfo(code=a.code, name=a.name, text=a.text, settings=[
            out.SettingInfo(name=x.name, label=x.label, kind=x.kind.value, required=x.required, help=x.help or "", choices=list(x.choices)) for x in a.settings])
            for a in ALGORITHMS.values()])
