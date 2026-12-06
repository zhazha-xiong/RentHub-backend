"""订单与支付的业务规则与事务边界（02 第 3.4 节、第 4.1 节状态机）。

要点：
- 下单在同一事务里完成「校验 → 写订单与快照 → 房源 online→locked」，房源用条件更新防并发；
- 金额在下单时按房源当前价格算一次并冻结，之后改价不影响；
- 每次流转写 `order_status_logs`；
- 拒单/取消只在**存在成功 pay 流水**时写退款；
- 支付按 `(order_id, Idempotency-Key)` 幂等，同订单换 key 重复支付报 `PAYMENT_NOT_ALLOWED`。
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.storage import public_url
from app.models.listing import Listing
from app.models.order import Order
from app.repositories import listing_repo, order_repo, user_repo
from app.schemas.order import (
    OrderCancelReq,
    OrderCreateReq,
    OrderDetail,
    OrderLogOut,
    OrderOut,
    OrderPage,
    OrderRejectReq,
    PaymentOut,
)
from app.services import notification_hook, order_number, qualification_service

#: 具备「可下单」状态的房源
_ORDERABLE = "online"


# ------------------------------------------------------------------ 出参拼装


def _snapshot_of(listing: Listing) -> dict[str, Any]:
    """下单时的房源快照：之后房源改价或改字段都不影响这张单。"""
    return {
        "listing_id": listing.id,
        "title": listing.title,
        "region_code": listing.region_code,
        "community": listing.community,
        "address": listing.address,
        "rooms": listing.rooms,
        "halls": listing.halls,
        "baths": listing.baths,
        "area": str(listing.area),
        "floor": listing.floor,
        "total_floor": listing.total_floor,
        "orientation": listing.orientation,
        "decoration": listing.decoration,
        "house_type": listing.house_type,
        "rent_type": listing.rent_type,
        "has_elevator": listing.has_elevator,
        "rent": listing.rent,
        "deposit": listing.deposit,
        "service_fee_rate": str(listing.service_fee_rate),
        "available_date": listing.available_date.isoformat(),
        "min_lease_months": listing.min_lease_months,
        "merchant_id": listing.merchant_id,
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def to_out(order: Order) -> OrderOut:
    return OrderOut(
        id=order.id,
        order_no=order.order_no,
        status=order.status,
        listing_id=order.listing_id,
        snapshot=order.snapshot,
        rent=order.rent,
        months=order.months,
        deposit=order.deposit,
        service_fee=order.service_fee,
        total_amount=order.total_amount,
        check_in_date=order.check_in_date.isoformat(),
        created_at=_iso(order.created_at) or "",
    )


def payment_out(payment) -> PaymentOut:
    return PaymentOut(
        id=payment.id,
        order_id=payment.order_id,
        type=payment.type,
        amount=payment.amount,
        trade_no=payment.trade_no,
        created_at=_iso(payment.created_at) or "",
    )


def _can_actions(
    order: Order, viewer_id: int, viewer_role: str, *, paid: bool = False
) -> dict[str, bool]:
    is_merchant_owner = viewer_role == "merchant" and viewer_id == order.merchant_id
    is_tenant_owner = viewer_role == "tenant" and viewer_id == order.tenant_id
    return {
        "can_confirm": is_merchant_owner and order.status == "pending",
        "can_reject": is_merchant_owner and order.status == "pending",
        "can_complete": is_merchant_owner and order.status == "confirmed",
        "can_cancel": is_tenant_owner and order.status == "pending",
        "can_pay": is_tenant_owner and order.status == "pending" and not paid,
    }


def to_detail(db: Session, order: Order, viewer_id: int, viewer_role: str) -> OrderDetail:
    listing = listing_repo.get(db, order.listing_id, include_deleted=True)
    cover = None
    if listing is not None:
        images = listing_repo.images_of(db, [listing.id]).get(listing.id, [])
        if images:
            cover = public_url(images[0].object_key)

    logs = []
    for log in order_repo.logs_of(db, order.id):
        operator = (
            user_repo.get_by_id(db, log.operator_id, include_deleted=True)
            if log.operator_id
            else None
        )
        if operator is not None:
            name = operator.nickname
        elif log.operator_type == "system":
            name = "系统"
        else:
            name = "未知"
        logs.append(
            OrderLogOut(
                from_status=log.from_status,
                to_status=log.to_status,
                operator_name=name,
                reason=log.reason,
                created_at=_iso(log.created_at) or "",
            )
        )

    raw_payments = order_repo.payments_of(db, order.id)
    paid = any(item.type == "pay" and item.status == "success" for item in raw_payments)
    return OrderDetail(
        **to_out(order).model_dump(),
        listing_title=(order.snapshot or {}).get("title", ""),
        cover=cover,
        logs=logs,
        payments=[payment_out(item) for item in raw_payments],
        **_can_actions(order, viewer_id, viewer_role, paid=paid),
    )


# ------------------------------------------------------------------ 下单


def create_order(db: Session, tenant_id: int, payload: OrderCreateReq) -> OrderDetail:
    listing = listing_repo.get(db, payload.listing_id)
    if listing is None:
        raise AppError(ErrorCode.LISTING_NOT_FOUND, "房源不存在")
    if listing.merchant_id == tenant_id:
        raise AppError(ErrorCode.AUTH_FORBIDDEN, "不能租自己发布的房源")
    if listing.status == "locked":
        raise AppError(ErrorCode.LISTING_LOCKED, "房源已被其他订单锁定")
    if listing.status != _ORDERABLE:
        raise AppError(
            ErrorCode.LISTING_STATUS_INVALID,
            "当前房源状态不可下单",
            {"status": listing.status},
        )
    # 资质闸门：商家未通过资质不得对外接单
    qualification_service.ensure_approved(db, listing.merchant_id)

    tenant = user_repo.get_by_id(db, tenant_id)
    contact_phone = payload.contact_phone or (tenant.phone if tenant else None)
    if not contact_phone:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "参数校验失败",
            {"fields": {"contact_phone": "请填写联系方式"}},
        )
    if not tenant or not _PHONE_LIKE(contact_phone):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "参数校验失败",
            {"fields": {"contact_phone": "手机号格式不正确"}},
        )

    # 房源先置 locked（条件更新），没抢到就是别人先下单
    if not listing_repo.lock_listing(db, listing.id):
        raise AppError(ErrorCode.LISTING_LOCKED, "房源已被其他订单锁定")

    amounts = order_number.amount_breakdown(
        rent=listing.rent,
        rate=Decimal(listing.service_fee_rate),
        months=payload.months,
        deposit=listing.deposit,
    )

    order = Order(
        tenant_id=tenant_id,
        merchant_id=listing.merchant_id,
        listing_id=listing.id,
        snapshot=_snapshot_of(listing),
        rent=amounts["rent"],
        months=amounts["months"],
        deposit=amounts["deposit"],
        service_fee=amounts["service_fee"],
        total_amount=amounts["total_amount"],
        occupant_count=payload.occupant_count or 2,
        contact_phone=contact_phone,
        remark=payload.remark,
        status="pending",
        check_in_date=payload.check_in_date,
    )
    # 订单号冲突由 insert_with_order_no 内部用 SAVEPOINT 重试；
    # 这里不 rollback，失败时让异常冒到全局处理器，整个请求事务随之中止。
    order_number.insert_with_order_no(db, order)

    order_repo.add_log(
        db,
        order_id=order.id,
        from_status=None,
        to_status="pending",
        operator_id=tenant_id,
        reason=None,
    )
    notification_hook.on_order_created(db, order)
    db.commit()
    db.refresh(order)
    return to_detail(db, order, tenant_id, "tenant")


def _PHONE_LIKE(value: str) -> bool:  # noqa: N802 - 保持常量大写风格
    import re

    return bool(re.fullmatch(r"1[3-9]\d{9}", value))


# ------------------------------------------------------------------ 查询


def list_orders(
    db: Session,
    *,
    viewer_id: int,
    viewer_role: str,
    status: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> OrderPage:
    tenant_id = viewer_id if viewer_role == "tenant" else None
    merchant_id = viewer_id if viewer_role == "merchant" else None

    before = None
    if cursor:
        from app.services.search_service import SortKey

        key = SortKey.decode(cursor)
        before = (datetime.fromisoformat(str(key.primary)), key.id)

    limit = max(1, min(limit, 50))
    rows = order_repo.list_page(
        db,
        tenant_id=tenant_id,
        merchant_id=merchant_id,
        status=status,
        limit=limit,
        before=before,
    )
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        tail = rows[-1]
        from app.services.search_service import SortKey

        next_cursor = SortKey(primary=_iso(tail.created_at) or "", id=tail.id).encode()
    return OrderPage(items=[to_out(item) for item in rows], next_cursor=next_cursor)


def get_detail(
    db: Session, order_id: int, viewer_id: int, viewer_role: str
) -> OrderDetail:
    order = order_repo.get(db, order_id)
    if order is None:
        raise AppError(ErrorCode.ORDER_NOT_FOUND, "订单不存在")
    if viewer_role == "admin":
        return to_detail(db, order, viewer_id, viewer_role)
    if order.tenant_id != viewer_id and order.merchant_id != viewer_id:
        raise AppError(ErrorCode.ORDER_NOT_FOUND, "订单不存在")
    return to_detail(db, order, viewer_id, viewer_role)


# ------------------------------------------------------------------ 状态流转


def _load_for_merchant(db: Session, order_id: int, merchant_id: int) -> Order:
    order = order_repo.get(db, order_id)
    if order is None:
        raise AppError(ErrorCode.ORDER_NOT_FOUND, "订单不存在")
    if order.merchant_id != merchant_id:
        raise AppError(ErrorCode.AUTH_FORBIDDEN, "无权操作该订单")
    return order


def _load_for_tenant(db: Session, order_id: int, tenant_id: int) -> Order:
    order = order_repo.get(db, order_id)
    if order is None:
        raise AppError(ErrorCode.ORDER_NOT_FOUND, "订单不存在")
    if order.tenant_id != tenant_id:
        raise AppError(ErrorCode.AUTH_FORBIDDEN, "无权操作该订单")
    return order


def _ensure_status(order: Order, expected: str, action: str) -> None:
    if order.status != expected:
        raise AppError(
            ErrorCode.ORDER_STATUS_INVALID,
            "订单当前状态不允许该操作",
            {"from": order.status, "action": action},
        )


def _release_listing(db: Session, listing_id: int) -> None:
    """拒单/取消时释放房源：locked → online。"""
    listing_repo.unlock_listing(db, listing_id)


def _write_refund_if_paid(db: Session, order: Order) -> None:
    """只有存在成功 pay 流水才写退款，避免未支付订单凭空多一条退款。"""
    paid = order_repo.successful_pay(db, order.id)
    if paid is None or order_repo.refund_exists(db, order.id):
        return
    order_repo.add_payment(
        db,
        order_id=order.id,
        type_="refund",
        amount=paid.amount,
        trade_no=f"RF{order.order_no}-{paid.id}",
        parent_payment_id=paid.id,
    )
    notification_hook.on_refund_issued(db, order, paid.amount)


def confirm_order(db: Session, order_id: int, merchant_id: int) -> OrderDetail:
    order = _load_for_merchant(db, order_id, merchant_id)
    _ensure_status(order, "pending", "confirm")

    now = datetime.now(UTC)
    if not order_repo.locked_status_update(
        db, order.id, "pending", "confirmed", confirmed_at=now
    ):
        raise AppError(ErrorCode.ORDER_CONFLICT, "订单状态已被并发修改")

    listing_repo.rent_listing(db, order.listing_id)
    order_repo.add_log(
        db,
        order_id=order.id,
        from_status="pending",
        to_status="confirmed",
        operator_id=merchant_id,
        reason=None,
    )
    notification_hook.on_order_confirmed(db, order)
    db.commit()
    db.refresh(order)
    return to_detail(db, order, merchant_id, "merchant")


def reject_order(
    db: Session, order_id: int, merchant_id: int, payload: OrderRejectReq
) -> OrderDetail:
    order = _load_for_merchant(db, order_id, merchant_id)
    _ensure_status(order, "pending", "reject")

    now = datetime.now(UTC)
    if not order_repo.locked_status_update(
        db, order.id, "pending", "rejected", reason=payload.reason, closed_at=now
    ):
        raise AppError(ErrorCode.ORDER_CONFLICT, "订单状态已被并发修改")

    _release_listing(db, order.listing_id)
    _write_refund_if_paid(db, order)
    order_repo.add_log(
        db,
        order_id=order.id,
        from_status="pending",
        to_status="rejected",
        operator_id=merchant_id,
        reason=payload.reason,
    )
    notification_hook.on_order_rejected(db, order, payload.reason)
    db.commit()
    db.refresh(order)
    return to_detail(db, order, merchant_id, "merchant")


def cancel_order(
    db: Session, order_id: int, tenant_id: int, payload: OrderCancelReq
) -> OrderDetail:
    order = _load_for_tenant(db, order_id, tenant_id)
    _ensure_status(order, "pending", "cancel")

    now = datetime.now(UTC)
    if not order_repo.locked_status_update(
        db, order.id, "pending", "cancelled", reason=payload.reason, closed_at=now
    ):
        raise AppError(ErrorCode.ORDER_CONFLICT, "订单状态已被并发修改")

    _release_listing(db, order.listing_id)
    _write_refund_if_paid(db, order)
    order_repo.add_log(
        db,
        order_id=order.id,
        from_status="pending",
        to_status="cancelled",
        operator_id=tenant_id,
        reason=payload.reason,
    )
    notification_hook.on_order_cancelled(db, order, payload.reason)
    db.commit()
    db.refresh(order)
    return to_detail(db, order, tenant_id, "tenant")


def complete_order(db: Session, order_id: int, merchant_id: int) -> OrderDetail:
    order = _load_for_merchant(db, order_id, merchant_id)
    _ensure_status(order, "confirmed", "complete")

    now = datetime.now(UTC)
    if not order_repo.locked_status_update(
        db, order.id, "confirmed", "completed", completed_at=now
    ):
        raise AppError(ErrorCode.ORDER_CONFLICT, "订单状态已被并发修改")

    order_repo.add_log(
        db,
        order_id=order.id,
        from_status="confirmed",
        to_status="completed",
        operator_id=merchant_id,
        reason=None,
    )
    notification_hook.on_order_completed(db, order)
    db.commit()
    db.refresh(order)
    return to_detail(db, order, merchant_id, "merchant")


# ------------------------------------------------------------------ 支付


def pay_order(
    db: Session, order_id: int, tenant_id: int, idempotency_key: str
) -> PaymentOut:
    """支付：作用域 (order_id, Idempotency-Key)，同 key 返回首次结果。"""
    from app.core import cache

    order = _load_for_tenant(db, order_id, tenant_id)

    scope_key = f"pay:{order_id}:{idempotency_key}"
    cached = cache.get(scope_key)
    if cached is not None:
        payment_id = int(cached)
        for item in order_repo.payments_of(db, order_id):
            if item.id == payment_id:
                return payment_out(item)
        # 缓存里有但库里没有（极少见：事务回滚未清缓存），按首次重算
        cache.delete(scope_key)

    if order.status != "pending":
        raise AppError(
            ErrorCode.PAYMENT_NOT_ALLOWED,
            "当前订单状态不可支付",
            {"status": order.status},
        )
    if order_repo.successful_pay(db, order.id) is not None:
        raise AppError(
            ErrorCode.PAYMENT_NOT_ALLOWED,
            "该订单已支付，换一个幂等键不重复扣款",
            {"order_id": order.id},
        )

    payment = order_repo.add_payment(
        db,
        order_id=order.id,
        type_="pay",
        amount=order.total_amount,
        trade_no=f"PAY{order.order_no}",
    )
    order_repo.add_log(
        db,
        order_id=order.id,
        from_status="pending",
        to_status="pending",
        operator_id=tenant_id,
        reason="支付成功",
    )
    notification_hook.on_order_paid(db, order)
    db.commit()
    cache.set_with_ttl(scope_key, str(payment.id), 24 * 3600)
    return payment_out(payment)


def list_payments(
    db: Session,
    order_id: int,
    viewer_id: int,
    viewer_role: str,
    limit: int = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    order = order_repo.get(db, order_id)
    if order is None:
        raise AppError(ErrorCode.ORDER_NOT_FOUND, "订单不存在")
    if (
        viewer_role != "admin"
        and order.tenant_id != viewer_id
        and order.merchant_id != viewer_id
    ):
        raise AppError(ErrorCode.ORDER_NOT_FOUND, "订单不存在")

    before_id = None
    if cursor:
        try:
            before_id = int(cursor)
        except ValueError as exc:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "游标不合法", {"fields": {"cursor": "无法解析"}}
            ) from exc

    limit = max(1, min(limit, 50))
    rows = order_repo.pages_of_payments(db, order_id, limit=limit, before_id=before_id)
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = str(rows[-1].id)
    return {"items": [payment_out(item) for item in rows], "next_cursor": next_cursor}
