"""M0 横切契约的单元测试（本地可跑，不依赖数据库与 Redis）。"""

from __future__ import annotations

import pytest
from app.core.errors import ERROR_HTTP_STATUS, AppError, ErrorCode


def test_every_error_code_has_http_status() -> None:
    """02 1.7 节的每个错误码都必须有 HTTP 状态码映射。"""
    missing = [code for code in ErrorCode if code not in ERROR_HTTP_STATUS]
    assert missing == [], f"缺少 HTTP 状态码：{missing}"


@pytest.mark.parametrize(
    ("code", "status"),
    [
        (ErrorCode.AUTH_REQUIRED, 401),
        (ErrorCode.AUTH_LOCKED, 423),
        (ErrorCode.AUTH_FORBIDDEN, 403),
        (ErrorCode.AUTH_ACCOUNT_DISABLED, 403),
        (ErrorCode.QUAL_NOT_APPROVED, 403),
        (ErrorCode.QUAL_REJECT_REASON_REQUIRED, 422),
        (ErrorCode.LISTING_LOCKED, 409),
        (ErrorCode.ORDER_CONFLICT, 409),
        (ErrorCode.PAYMENT_IDEMPOTENT_REPLAY, 200),
        (ErrorCode.AI_UPSTREAM_UNAVAILABLE, 503),
        (ErrorCode.INTERNAL_ERROR, 500),
    ],
)
def test_error_status_matches_contract(code: ErrorCode, status: int) -> None:
    assert ERROR_HTTP_STATUS[code] == status
    assert AppError(code, "x").status_code == status


def test_app_error_keeps_details() -> None:
    err = AppError(ErrorCode.ORDER_STATUS_INVALID, "订单状态不允许", {"from": "completed"})
    assert err.details == {"from": "completed"}
    assert err.message == "订单状态不允许"
