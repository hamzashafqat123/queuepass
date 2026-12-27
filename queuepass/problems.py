"""Every error leaves the API as RFC 9457 problem+json."""

from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from starlette.exceptions import HTTPException

from queuepass.room import UnknownEvent


class Problem(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def _response(status: int, code: str, detail: str, headers: Any = None) -> JSONResponse:
    title = HTTPStatus(status).phrase
    body = {"type": "about:blank", "title": title, "status": status, "code": code, "detail": detail}
    return JSONResponse(body, status, headers=headers, media_type="application/problem+json")


def install(app: FastAPI) -> None:
    @app.exception_handler(Problem)
    async def problem(_: Request, error: Problem) -> JSONResponse:
        return _response(error.status, error.code, error.detail)

    @app.exception_handler(UnknownEvent)
    async def unknown_event(_: Request, error: UnknownEvent) -> JSONResponse:
        return _response(404, "unknown_event", "There is no waiting room for this event.")

    @app.exception_handler(RedisError)
    async def store_down(_: Request, error: RedisError) -> JSONResponse:
        # Fail closed: without Redis nobody can tell who may come in.
        detail = "The waiting room cannot be reached. Your place is kept; try again shortly."
        return _response(503, "store_unavailable", detail, {"Retry-After": "5"})

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        detail = "; ".join(f"{e['loc'][-1]}: {e['msg']}" for e in error.errors())
        return _response(422, "invalid_request", detail)

    @app.exception_handler(HTTPException)
    async def http(_: Request, error: HTTPException) -> JSONResponse:
        return _response(error.status_code, "http_error", str(error.detail), error.headers)
