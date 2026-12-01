"""业务异常与错误码。

错误码与 `docs/backend/02-契约与数据模型.md` 1.7 节一一对应，只增不改；
新增错误码必须先改 02 再改这里。
"""

from __future__ import annotations

from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    AUTH_INVALID_CREDENTIAL = "AUTH_INVALID_CREDENTIAL"
    AUTH_ROLE_MISMATCH = "AUTH_ROLE_MISMATCH"
    AUTH_LOCKED = "AUTH_LOCKED"
    AUTH_FORBIDDEN = "AUTH_FORBIDDEN"
    AUTH_ACCOUNT_EXISTS = "AUTH_ACCOUNT_EXISTS"
    AUTH_ACCOUNT_DISABLED = "AUTH_ACCOUNT_DISABLED"
    QUAL_NOT_APPROVED = "QUAL_NOT_APPROVED"
    QUAL_STATUS_INVALID = "QUAL_STATUS_INVALID"
    QUAL_REJECT_REASON_REQUIRED = "QUAL_REJECT_REASON_REQUIRED"
    LISTING_NOT_FOUND = "LISTING_NOT_FOUND"
    LISTING_LOCKED = "LISTING_LOCKED"
    LISTING_STATUS_INVALID = "LISTING_STATUS_INVALID"
    LISTING_IMAGE_LIMIT = "LISTING_IMAGE_LIMIT"
    ORDER_NOT_FOUND = "ORDER_NOT_FOUND"
    ORDER_STATUS_INVALID = "ORDER_STATUS_INVALID"
    ORDER_CONFLICT = "ORDER_CONFLICT"
    ORDER_AMOUNT_MISMATCH = "ORDER_AMOUNT_MISMATCH"
    PAYMENT_IDEMPOTENT_REPLAY = "PAYMENT_IDEMPOTENT_REPLAY"
    PAYMENT_NOT_ALLOWED = "PAYMENT_NOT_ALLOWED"
    AI_SESSION_NOT_FOUND = "AI_SESSION_NOT_FOUND"
    AI_UPSTREAM_UNAVAILABLE = "AI_UPSTREAM_UNAVAILABLE"
    NOT_FOUND = "NOT_FOUND"
    INTERNAL_ERROR = "INTERNAL_ERROR"


#: 错误码 → HTTP 状态码。02 1.7 节的表照抄，不要在调用点各写各的。
ERROR_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.AUTH_REQUIRED: 401,
    ErrorCode.AUTH_INVALID_CREDENTIAL: 401,
    ErrorCode.AUTH_ROLE_MISMATCH: 403,
    ErrorCode.AUTH_LOCKED: 423,
    ErrorCode.AUTH_FORBIDDEN: 403,
    ErrorCode.AUTH_ACCOUNT_EXISTS: 409,
    ErrorCode.AUTH_ACCOUNT_DISABLED: 403,
    ErrorCode.QUAL_NOT_APPROVED: 403,
    ErrorCode.QUAL_STATUS_INVALID: 409,
    ErrorCode.QUAL_REJECT_REASON_REQUIRED: 422,
    ErrorCode.LISTING_NOT_FOUND: 404,
    ErrorCode.LISTING_LOCKED: 409,
    ErrorCode.LISTING_STATUS_INVALID: 409,
    ErrorCode.LISTING_IMAGE_LIMIT: 422,
    ErrorCode.ORDER_NOT_FOUND: 404,
    ErrorCode.ORDER_STATUS_INVALID: 409,
    ErrorCode.ORDER_CONFLICT: 409,
    ErrorCode.ORDER_AMOUNT_MISMATCH: 409,
    ErrorCode.PAYMENT_IDEMPOTENT_REPLAY: 200,
    ErrorCode.PAYMENT_NOT_ALLOWED: 409,
    ErrorCode.AI_SESSION_NOT_FOUND: 404,
    ErrorCode.AI_UPSTREAM_UNAVAILABLE: 503,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.INTERNAL_ERROR: 500,
}


class AppError(Exception):
    """业务异常。由全局处理器转成四字段响应，路由里不要手写 return 错误体。"""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        details: dict[str, Any] | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.status_code = status_code or ERROR_HTTP_STATUS.get(code, 500)


def not_found(code: ErrorCode = ErrorCode.NOT_FOUND, message: str = "资源不存在") -> AppError:
    return AppError(code, message)


def forbidden(message: str = "无权访问") -> AppError:
    return AppError(ErrorCode.AUTH_FORBIDDEN, message)
