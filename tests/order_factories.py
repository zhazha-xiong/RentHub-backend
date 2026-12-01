"""订单相关的造数据工厂。"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.models.order import Order, OrderStatusLog, Payment
from app.services.order_number import amount_breakdown
from sqlalchemy.orm import Session


def order_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "months": 12,
        "check_in_date": (date.today() + timedelta(days=10)).isoformat(),
        # 契约里 contact_phone 必填，默认预填账号手机号；测试账号没手机号时显式给一个
        "contact_phone": "13800138000",
    }
    payload.update(overrides)
    return payload


def make_order(
    db: Session,
    *,
    tenant_id: int,
    merchant_id: int,
    listing_id: int,
    status: str = "pending",
    months: int = 12,
    rent: int = 320000,
    deposit: int = 320000,
    rate: Decimal = Decimal("0.050"),
    order_no: str = "RH20261201-000001",
    created_at=None,
    **overrides: Any,
) -> Order:
    amounts = amount_breakdown(rent=rent, rate=rate, months=months, deposit=deposit)
    data: dict[str, Any] = {
        "tenant_id": tenant_id,
        "merchant_id": merchant_id,
        "listing_id": listing_id,
        "snapshot": {"title": "测试房源", "rent": rent},
        "rent": amounts["rent"],
        "months": amounts["months"],
        "deposit": amounts["deposit"],
        "service_fee": amounts["service_fee"],
        "total_amount": amounts["total_amount"],
        "occupant_count": 2,
        "contact_phone": "13800138000",
        "remark": None,
        "status": status,
        "check_in_date": date.today() + timedelta(days=10),
    }
    data.update(overrides)
    order = Order(order_no=order_no, **data)
    if created_at is not None:
        order.created_at = created_at
    db.add(order)
    db.flush()
    db.add(
        OrderStatusLog(
            order_id=order.id,
            from_status=None,
            to_status="pending",
            operator_id=tenant_id,
            operator_type="user",
        )
    )
    db.flush()
    return order


def make_payment(
    db: Session,
    *,
    order_id: int,
    type_: str = "pay",
    amount: int = 4176000,
    trade_no: str = "PAY20261201-000001",
    parent_payment_id: int | None = None,
) -> Payment:
    payment = Payment(
        order_id=order_id,
        type=type_,
        amount=amount,
        trade_no=trade_no,
        parent_payment_id=parent_payment_id,
        status="success",
        channel="mock",
    )
    db.add(payment)
    db.flush()
    return payment
