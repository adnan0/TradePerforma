"""The API and the website at one address. The API only translates: it reads an entry, calls a use case, and puts the answer into words. It calculates nothing."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from starlette.types import ASGIApp

from trade_performer.bootstrap import App

from . import errors
from .protection import Protection
from .routes import blotter, general, imports, performance, sessions, tickets
from .site import site

ROOT = Path(__file__).resolve().parents[3]
BUILT = ROOT / "web" / "dist" / "web" / "browser"
FORM = 1024 ** 2                                # Room for the other entries that come with a file


def create_api(app: App, folder: Path = BUILT) -> ASGIApp:
    api = FastAPI(title="TRADE PERFORMER", docs_url=None, redoc_url=None, openapi_url=None)     # The pages for the documentation would load files from other servers
    api.state.app = app
    errors.register(api)
    for part in (general, sessions, blotter, tickets, imports, performance):
        api.include_router(part.router, prefix="/api")
    api.include_router(site(folder))
    # Around everything, and not added as a middleware: the answer to an unexpected error is made outside of those, and it needs the same protection
    return Protection(api, max_bytes=app.settings.upload_max_mb * 1024 ** 2 + FORM)
