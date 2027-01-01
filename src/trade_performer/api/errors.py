"""Errors as the website gets them: a code, a message for the user, and nothing about keys, addresses, or program code."""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from trade_performer.application.errors import AppError, DatabaseUnavailable, DataUnavailable

log = logging.getLogger("trade_performer")
STATUS = {"DATABASE_UNAVAILABLE": 503, "DATA_UNAVAILABLE": 503, "INDEX_UNAVAILABLE": 503, "LLM_UNAVAILABLE": 503, "WRONG_SESSION": 404, "NOT_FOUND": 404, "REPEAT_IMPORT": 409,
          "MAINTAINER_ONLY": 403, "FEATURE_DISABLED": 403, "BUDGET_REACHED": 429}            # Every other error of the application is a wrong entry: 422
UNEXPECTED = "Something went wrong, and nothing was saved. The exact reason is in the terminal in which the app runs."


def problem(status: int, code: str, message: str, reasons: list[str] | None = None) -> JSONResponse:
    return JSONResponse({"code": code, "message": message, "reasons": reasons or []}, status)


def register(api: FastAPI) -> None:
    @api.exception_handler(AppError)
    def expected(request: Request, exc: AppError) -> JSONResponse:
        if isinstance(exc, DatabaseUnavailable):
            log.error("The database does not answer: %s", exc.__cause__)
        return problem(STATUS.get(exc.code, 422), exc.code, exc.message, exc.reasons if isinstance(exc, DataUnavailable) else None)

    @api.exception_handler(RequestValidationError)
    def wrong_entry(request: Request, exc: RequestValidationError) -> JSONResponse:
        """The website checks every entry itself, so this is a mistake of the website. The value is not repeated, because it can be private."""
        places = [".".join(str(x) for x in e["loc"]) + f": {e['msg']}" for e in exc.errors()]
        log.warning("A request did not have the agreed form: %s", "; ".join(places))
        return problem(422, "INVALID_REQUEST", "The app could not read this entry.", places)

    @api.exception_handler(HTTPException)
    def no_such_address(request: Request, exc: HTTPException) -> JSONResponse:
        return problem(exc.status_code, "NOT_FOUND" if exc.status_code == 404 else "REFUSED", "This address does not exist." if exc.status_code == 404 else "This is not possible here.")

    @api.exception_handler(Exception)
    def unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.error("Unexpected error in %s %s: %s", request.method, request.url.path, type(exc).__name__)        # The server writes the details below this line
        return problem(500, "UNEXPECTED", UNEXPECTED)
