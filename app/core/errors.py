from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.messages import (
    FILE_TOO_LARGE,
    INVALID_MEDIA_TYPE,
    UNKNOWN_ERROR,
    VALIDATION_ERROR,
    default_status_message,
)

logger = logging.getLogger(__name__)


class APIError(Exception):
    def __init__(self, status_code: int, message: str | None = None) -> None:
        self.status_code = status_code
        self.message = message or default_status_message(status_code)
        super().__init__(self.message)


def _flatten_validation_messages(errors: Sequence[dict[str, Any]]) -> list[str]:
    messages: list[str] = []
    for error in errors:
        message = str(error.get("msg", VALIDATION_ERROR))
        messages.append(message)
    return messages


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(APIError)
    async def handle_api_error(_: Request, exc: APIError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"message": exc.message},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "message": VALIDATION_ERROR,
                "errors": _flatten_validation_messages(exc.errors()),
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 413:
            message = FILE_TOO_LARGE
        elif exc.status_code == 415:
            message = INVALID_MEDIA_TYPE
        elif isinstance(exc.detail, str) and exc.detail:
            message = exc.detail
        else:
            message = default_status_message(exc.status_code)
        return JSONResponse(
            status_code=exc.status_code,
            content={"message": message},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled error while processing %s %s",
            request.method,
            request.url.path,
            exc_info=exc,
        )
        return JSONResponse(
            status_code=500,
            content={"message": UNKNOWN_ERROR},
        )
