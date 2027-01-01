"""Start the website and its API: python -m trade_performer.api"""
from __future__ import annotations

import argparse
import logging
import socket
import sys
import threading
import webbrowser

import uvicorn

from trade_performer.bootstrap import build
from trade_performer.infrastructure.config.settings import get_settings

from .server import BUILT, create_api

HOST = "127.0.0.1"                              # Only this computer can reach the app


def is_taken(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, port)) == 0


def main() -> None:
    settings = get_settings()
    options = argparse.ArgumentParser(prog="python -m trade_performer.api", description="Starts the TRADE PERFORMER website on this computer.")
    options.add_argument("--port", type=int, default=settings.web_port, help=f"instead of {settings.web_port}")
    options.add_argument("--no-browser", action="store_true", help="do not open the website in the browser")
    chosen = options.parse_args()
    logging.basicConfig(level=settings.log_level.upper(), format="%(levelname)s %(name)s: %(message)s")
    if is_taken(chosen.port):
        sys.exit(f"Port {chosen.port} is already in use. Is the app running already? Otherwise choose another port with --port or with WEB_PORT in .env.")
    if not (BUILT / "index.html").is_file():
        print("The website is not built yet. Run `npm ci` and `npm run build` in the folder `web`. The API starts without it.")
    address = f"http://localhost:{chosen.port}"
    print(f"TRADE PERFORMER is at {address}  (Ctrl+C stops it)")
    if not chosen.no_browser:
        threading.Timer(1.5, webbrowser.open, (address,)).start()
    uvicorn.run(create_api(build(settings)), host=HOST, port=chosen.port, log_level="warning", server_header=False)


if __name__ == "__main__":
    main()
