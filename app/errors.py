"""Failures a person can be told about. Every one leaves the API in the same shape."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

logger = logging.getLogger(__name__)


class Problem(Exception):
    """`message` is for the person, in plain words. `kind` is for the code that handles it."""

    def __init__(self, status: int, kind: str, message: str, detail: str = "", **extra):
        super().__init__(message)
        self.status = status
        self.kind = kind
        self.message = message
        self.detail = detail
        self.extra = extra

    def as_dict(self) -> dict:
        return {"kind": self.kind, "message": self.message, "detail": self.detail, **self.extra}


def not_found(what: str) -> Problem:
    return Problem(404, "not_found", f"This {what} does not exist, or it was deleted.")


def invalid(message: str, detail: str = "") -> Problem:
    return Problem(422, "invalid", message, detail)


def signed_out(message: str = "Sign in again.") -> Problem:
    return Problem(401, "signed_out", message)


def answer(problem: Problem) -> JSONResponse:
    headers = {"Retry-After": str(problem.extra["retry_after"])} if problem.extra.get("retry_after") else None
    return JSONResponse({"error": problem.as_dict()}, status_code=problem.status, headers=headers)


async def _on_problem(_request: Request, problem: Problem) -> JSONResponse:
    return answer(problem)


async def _on_invalid_request(_request: Request, error: RequestValidationError) -> JSONResponse:
    first = error.errors()[0]
    field = ".".join(str(step) for step in first["loc"] if step != "body")
    return answer(invalid("Podium did not understand that request.", f"{field}: {first['msg']}"))


async def _on_http_error(_request: Request, error: HTTPException) -> JSONResponse:
    return answer(Problem(error.status_code, "http", str(error.detail)))


async def _on_gone(_request: Request, _error: ClientDisconnect) -> Response:
    """The browser went away in the middle of an upload. Nobody reads this answer, and nothing is broken."""
    return Response(status_code=499)


async def _on_crash(request: Request, error: Exception) -> JSONResponse:
    logger.error("%s %s failed", request.method, request.url.path, exc_info=error)
    return answer(Problem(500, "crash", "Something went wrong inside Podium. The log has the details."))


def install(app: FastAPI) -> None:
    app.add_exception_handler(Problem, _on_problem)
    app.add_exception_handler(RequestValidationError, _on_invalid_request)
    app.add_exception_handler(HTTPException, _on_http_error)
    app.add_exception_handler(ClientDisconnect, _on_gone)
    app.add_exception_handler(Exception, _on_crash)
