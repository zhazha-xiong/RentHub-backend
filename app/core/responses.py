"""trace_id 中间件、结构化日志、统一错误响应。

- 每个请求生成 trace_id，写响应头 `X-Trace-Id`，并打进该请求的所有日志。
- 失败响应统一四字段：code / message / details / trace_id。
- 日志为结构化 JSON，字段固定 ts、level、trace_id、path、user_id、code、ms。
"""

from __future__ import annotations

import json
import logging
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from contextvars import ContextVar
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

TRACE_HEADER = "X-Trace-Id"

_trace_id: ContextVar[str] = ContextVar("trace_id", default="-")
_user_id: ContextVar[int | None] = ContextVar("user_id", default=None)


def current_trace_id() -> str:
    return _trace_id.get()


def bind_user_id(user_id: int | None) -> None:
    _user_id.set(user_id)


class JsonFormatter(logging.Formatter):
    """固定字段的 JSON 日志，一条请求一行。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "trace_id": getattr(record, "trace_id", _trace_id.get()),
            "user_id": getattr(record, "user_id", _user_id.get()),
            "code": getattr(record, "code", None),
            "message": record.getMessage(),
        }
        for key in ("method", "path", "status", "ms"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(settings.LOG_LEVEL.upper())
    for noisy in ("uvicorn.access", "sqlalchemy.engine"):
        logging.getLogger(noisy).propagate = False


def error_response(
    status_code: int,
    code: ErrorCode,
    message: str,
    details: dict[str, Any] | None = None,
    trace_id: str | None = None,
) -> JSONResponse:
    tid = trace_id or current_trace_id()
    return JSONResponse(
        status_code=status_code,
        content={
            "code": code.value,
            "message": message,
            "details": details or {},
            "trace_id": tid,
        },
        headers={TRACE_HEADER: tid},
    )


class TraceMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming = request.headers.get(TRACE_HEADER)
        trace_id = incoming if incoming else uuid.uuid4().hex[:12]
        token = _trace_id.set(trace_id)
        _user_id.set(None)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers[TRACE_HEADER] = trace_id
            return response
        finally:
            elapsed = round((time.perf_counter() - started) * 1000, 2)
            logging.getLogger("renthub.access").info(
                "request",
                extra={
                    "trace_id": trace_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status": status,
                    "ms": elapsed,
                },
            )
            _trace_id.reset(token)


def _flatten_errors(errors: Sequence[Any]) -> dict[str, str]:
    """把 pydantic 的校验错误摊平成 {字段名: 原因}，供前端高亮字段。"""
    details: dict[str, str] = {}
    for err in errors:
        loc = [str(part) for part in err.get("loc", ()) if part not in ("body", "query", "path")]
        field = ".".join(loc) or "body"
        details[field] = err.get("msg", "参数不合法")
    return details


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return error_response(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(
            422,
            ErrorCode.VALIDATION_ERROR,
            "参数校验失败",
            {"fields": _flatten_errors(exc.errors())},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            code = ErrorCode.NOT_FOUND
        elif exc.status_code == 401:
            code = ErrorCode.AUTH_REQUIRED
        elif exc.status_code == 403:
            code = ErrorCode.AUTH_FORBIDDEN
        else:
            code = ErrorCode.INTERNAL_ERROR
        message = exc.detail if isinstance(exc.detail, str) else "请求失败"
        return error_response(exc.status_code, code, message)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        logging.getLogger("renthub.error").exception("unhandled", exc_info=exc)
        return error_response(500, ErrorCode.INTERNAL_ERROR, "服务器内部错误")
