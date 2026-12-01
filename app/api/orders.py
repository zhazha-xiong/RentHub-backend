"""订单与支付路由（02 第 3.4 节）。只做参数校验与编排。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Query

from app.core.deps import CurrentUser, DbDep
from app.core.errors import AppError, ErrorCode
from app.schemas.order import (
    OrderCancelReq,
    OrderCreateReq,
    OrderDetail,
    OrderPage,
    OrderRejectReq,
    PaymentPage,
)
from app.services import order_service

router = APIRouter(prefix="/orders", tags=["orders"])


def _role_of(user: object) -> str:
    role = getattr(user, "role", None)
    if role not in ("tenant", "merchant", "admin"):
        raise AppError(ErrorCode.AUTH_FORBIDDEN, "无权访问该资源")
    return str(role)


def _require_tenant(user: object) -> int:
    if _role_of(user) != "tenant":
        raise AppError(ErrorCode.AUTH_FORBIDDEN, "该操作仅限租客")
    return int(user.id)  # type: ignore[attr-defined]


def _require_merchant(user: object) -> int:
    if _role_of(user) != "merchant":
        raise AppError(ErrorCode.AUTH_FORBIDDEN, "该操作仅限商家")
    return int(user.id)  # type: ignore[attr-defined]


@router.post("", response_model=OrderDetail, status_code=201, summary="下单（锁定房源与金额）")
def create_order(db: DbDep, user: CurrentUser, payload: OrderCreateReq) -> OrderDetail:
    tenant_id = _require_tenant(user)
    return order_service.create_order(db, tenant_id, payload)


@router.get("", response_model=OrderPage, summary="订单列表（按角色收敛）")
def list_orders(
    db: DbDep,
    user: CurrentUser,
    status: str | None = None,
    limit: int = Query(default=20, ge=1),
    cursor: str | None = None,
) -> OrderPage:
    return order_service.list_orders(
        db,
        viewer_id=int(user.id),  # type: ignore[attr-defined]
        viewer_role=_role_of(user),
        status=status,
        limit=limit,
        cursor=cursor,
    )


@router.get("/{order_id}", response_model=OrderDetail, summary="订单详情")
def get_order(db: DbDep, user: CurrentUser, order_id: int) -> OrderDetail:
    return order_service.get_detail(
        db,
        order_id,
        viewer_id=int(user.id),  # type: ignore[attr-defined]
        viewer_role=_role_of(user),
    )


@router.post("/{order_id}/confirm", response_model=OrderDetail, summary="商家接单")
def confirm(db: DbDep, user: CurrentUser, order_id: int) -> OrderDetail:
    return order_service.confirm_order(db, order_id, _require_merchant(user))


@router.post("/{order_id}/reject", response_model=OrderDetail, summary="商家拒单")
def reject(
    db: DbDep, user: CurrentUser, order_id: int, payload: OrderRejectReq
) -> OrderDetail:
    return order_service.reject_order(db, order_id, _require_merchant(user), payload)


@router.post("/{order_id}/cancel", response_model=OrderDetail, summary="租客取消")
def cancel(
    db: DbDep, user: CurrentUser, order_id: int, payload: OrderCancelReq | None = None
) -> OrderDetail:
    return order_service.cancel_order(
        db, order_id, _require_tenant(user), payload or OrderCancelReq()
    )


@router.post("/{order_id}/complete", response_model=OrderDetail, summary="商家完成订单")
def complete(db: DbDep, user: CurrentUser, order_id: int) -> OrderDetail:
    return order_service.complete_order(db, order_id, _require_merchant(user))


@router.post("/{order_id}/pay", summary="支付（必须带 Idempotency-Key）")
def pay(
    db: DbDep,
    user: CurrentUser,
    order_id: int,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, object]:
    tenant_id = _require_tenant(user)
    if not idempotency_key or not idempotency_key.strip():
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "缺少 Idempotency-Key",
            {"fields": {"Idempotency-Key": "该请求头必填"}},
        )
    payment = order_service.pay_order(db, order_id, tenant_id, idempotency_key.strip())
    return payment.model_dump()


@router.get("/{order_id}/payments", response_model=PaymentPage, summary="订单支付流水")
def list_payments(
    db: DbDep,
    user: CurrentUser,
    order_id: int,
    limit: int = Query(default=20, ge=1),
    cursor: str | None = None,
) -> PaymentPage:
    body = order_service.list_payments(
        db,
        order_id,
        viewer_id=int(user.id),  # type: ignore[attr-defined]
        viewer_role=_role_of(user),
        limit=limit,
        cursor=cursor,
    )
    return PaymentPage(**body)
