"""The website itself: the files that `npm run build` writes to web/dist. Any address without a file gets the page, because the website finds the right screen by itself."""
from __future__ import annotations

import secrets
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse, Response
from starlette.exceptions import HTTPException

NONCE = "CSP_NONCE"                             # Stands in web/src/index.html wherever a new random value has to be for every answer
NOT_BUILT = ("<!doctype html><html lang=en><meta charset=utf-8><title>TRADE PERFORMER</title><h1>The website is not built yet</h1>"
             "<p>Run <code>npm ci</code> and <code>npm run build</code> in the folder <code>web</code>, then reload this page.</p>")


def policy(nonce: str) -> str:
    """The browser loads and runs only what comes from this program. Angular writes its styles into the page, and the nonce marks them as its own."""
    return (f"default-src 'none'; script-src 'self' 'nonce-{nonce}'; style-src 'self' 'nonce-{nonce}'; img-src 'self' data:; font-src 'self'; connect-src 'self'; "
            "base-uri 'self'; form-action 'none'; frame-ancestors 'none'")


def site(folder: Path) -> APIRouter:
    router, root = APIRouter(), folder.resolve()

    @router.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404)
        file = (root / path).resolve()
        if path and file.is_relative_to(root) and file.is_file() and file.name != "index.html":
            # The build puts a hash into the names of its files, so a changed file has a new name.
            return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable" if "-" in file.stem else "no-cache"})
        if path and "." in path.rsplit("/", 1)[-1]:     # A file that does not exist
            raise HTTPException(404)
        index, nonce = root / "index.html", secrets.token_urlsafe(16)
        html = index.read_text(encoding="utf-8").replace(NONCE, nonce) if index.is_file() else NOT_BUILT
        return HTMLResponse(html, 200 if index.is_file() else 503, headers={"Content-Security-Policy": policy(nonce), "Cache-Control": "no-store"})

    return router
