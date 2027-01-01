"""Only the website itself may use the API. A question to the assistant costs money, and so may a market price, so no other page in the browser may ask for one.

Three things stand in the way of another page:
- The name in the address must be localhost or 127.0.0.1. This stops a foreign name that points to this computer.
- Every request to the API needs the header `X-Trade-Performer`. A page at another address may not send it without being allowed to, and nothing here allows it (no CORS).
- The browser says where a request comes from. Anything but the same website is refused."""
from __future__ import annotations

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

HEADER = "x-trade-performer"
NAMES = ("localhost", "127.0.0.1")
READS = ("GET", "HEAD")
ALWAYS = {
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin", "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": "camera=(), geolocation=(), microphone=(), payment=(), usb=()",
}
NOTHING = "default-src 'none'; frame-ancestors 'none'"          # For everything but the page itself, which brings its own policy


def refusal(headers: Headers, method: str, path: str) -> str | None:
    """Why this request is not answered, or nothing when it is fine."""
    host = headers.get("host", "")
    if host.rpartition(":")[0] not in NAMES and host not in NAMES:
        return "This address is not allowed. Open the website at http://localhost."
    if not path.startswith("/api/"):
        return None if method in READS else "Only the API takes entries."
    if headers.get(HEADER) != "1":
        return "This request did not come from the website."
    if headers.get("sec-fetch-site", "same-origin") != "same-origin":
        return "This request came from another website."
    origin = headers.get("origin")
    if origin != f"http://{host}" and (origin is not None or method not in READS):
        return "This request came from another website."
    return None


class Protection:
    def __init__(self, app: ASGIApp, max_bytes: int):
        self._app, self._max = app, max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            if scope["type"] == "lifespan":             # Anything else, such as a websocket, is not offered
                await self._app(scope, receive, send)
            return

        async def protected(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in ALWAYS.items():
                    headers[name] = value
                headers.setdefault("Content-Security-Policy", NOTHING)
                if scope["path"].startswith("/api/"):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        headers = Headers(scope=scope)
        if reason := refusal(headers, scope["method"], scope["path"]):
            return await JSONResponse({"code": "REFUSED", "message": reason, "reasons": []}, 403)(scope, receive, protected)
        length = headers.get("content-length", "")
        if "transfer-encoding" in headers or (length and (not length.isdigit() or int(length) > self._max)):
            return await JSONResponse({"code": "TOO_LARGE", "message": f"The file is larger than {self._max // 1024 ** 2} MB.", "reasons": []}, 413)(scope, receive, protected)
        await self._app(scope, receive, protected)
