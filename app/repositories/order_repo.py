"""订单与支付的数据访问。业务判断不写在这里。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.order import Order, OrderStatusLog, Payment


def get(db: Session, order_id: int) -> Order | None:
    return db.execute(select(Order).where(Order.id == order_id)).scalar_one_or_none()


def create(db: Session, **fields: object) -> Order:
    order = Order(**fields)
    db.add(order)
    db.flush()
    return order


def locked_status_update(
    db: Session, order_id: int, from_status: str, to_status: str, **values: object
) -> bool:
    """条件更新：只有当前状态等于 from_status 才改，返回是否改到（并发流转靠它防重）。"""
    result = db.execute(
        update(Order)
        .where(Order.id == order_id, Order.status == from_status)
        .values(status=to_status, **values)
    )
    return bool(result.rowcount)


def add_log(
    db: Session,
    *,
    order_id: int,
    from_status: str | None,
    to_status: str,
    operator_id: int | None,
    operator_type: str = "user",
    reason: str | None = None,
) -> OrderStatusLog:
    log = OrderStatusLog(
        order_id=order_id,
        from_status=from_status,
        to_status=to_status,
        operator_id=operator_id,
        operator_type=operator_type,
        reason=reason,
    )
    db.add(log)
    db.flush()
    return log


def logs_of(db: Session, order_id: int) -> list[OrderStatusLog]:
    return list(
        db.execute(
            select(OrderStatusLog)
            .where(OrderStatusLog.order_id == order_id)
            .order_by(OrderStatusLog.created_at, OrderStatusLog.id)
        ).scalars()
    )


def scoped_query(db: Session, *, tenant_id: int | None, merchant_id: int | None):
    stmt = select(Order)
    if tenant_id is not None:
        stmt = stmt.where(Order.tenant_id == tenant_id)
    if merchant_id is not None:
        stmt = stmt.where(Order.merchant_id == merchant_id)
    return stmt


def count_for(db: Session, *, tenant_id: int | None, merchant_id: int | None) -> int:
    inner = scoped_query(db, tenant_id=tenant_id, merchant_id=merchant_id)
    return int(
        db.execute(select(func.count()).select_from(inner.subquery())).scalar_one()
    )


def list_page(
    db: Session,
    *,
    tenant_id: int | None,
    merchant_id: int | None,
    status: str | None = None,
    limit: int = 20,
    before: tuple[datetime, int] | None = None,
) -> list[Order]:
    stmt = scoped_query(db, tenant_id=tenant_id, merchant_id=merchant_id)
    if status:
        stmt = stmt.where(Order.status == status)
    if before is not None:
        created_at, last_id = before
        stmt = stmt.where(
            (Order.created_at < created_at)
            | ((Order.created_at == created_at) & (Order.id < last_id))
        )
    stmt = stmt.order_by(Order.created_at.desc(), Order.id.desc()).limit(limit + 1)
    return list(db.execute(stmt).scalars())


# ------------------------------------------------------------------ 支付


def payments_of(db: Session, order_id: int) -> list[Payment]:
    return list(
        db.execute(
            select(Payment)
            .where(Payment.order_id == order_id)
            .order_by(Payment.created_at, Payment.id)
        ).scalars()
    )


def successful_pay(db: Session, order_id: int) -> Payment | None:
    return db.execute(
        select(Payment)
        .where(
            Payment.order_id == order_id,
            Payment.type == "pay",
            Payment.status == "success",
        )
        .order_by(Payment.id)
        .limit(1)
    ).scalar_one_or_none()


def refund_exists(db: Session, order_id: int) -> bool:
    return (
        db.execute(
            select(Payment.id)
            .where(Payment.order_id == order_id, Payment.type == "refund")
            .limit(1)
        ).scalar_one_or_none()
        is not None
    )


def add_payment(
    db: Session,
    *,
    order_id: int,
    type_: str,
    amount: int,
    trade_no: str,
    parent_payment_id: int | None = None,
    status: str = "success",
    channel: str = "mock",
) -> Payment:
    payment = Payment(
        order_id=order_id,
        type=type_,
        amount=amount,
        trade_no=trade_no,
        parent_payment_id=parent_payment_id,
        status=status,
        channel=channel,
    )
    db.add(payment)
    db.flush()
    return payment


def pages_of_payments(
    db: Session, order_id: int, *, limit: int = 20, before_id: int | None = None
) -> list[Payment]:
    stmt = select(Payment).where(Payment.order_id == order_id)
    if before_id is not None:
        stmt = stmt.where(Payment.id < before_id)
    stmt = stmt.order_by(Payment.id.desc()).limit(limit + 1)
    return list(db.execute(stmt).scalars())


def pending_older_than(db: Session, cutoff: datetime) -> list[Order]:
    return list(
        db.execute(
            select(Order).where(Order.status == "pending", Order.created_at < cutoff)
        ).scalars()
    )


def count_active_for_listing(db: Session, listing_id: int) -> int:
    """该房源在途订单数（pending / confirmed），用于删除前的拦截。"""
    return int(
        db.execute(
            select(func.count())
            .select_from(Order)
            .where(
                Order.listing_id == listing_id,
                Order.status.in_(("pending", "confirmed")),
            )
        ).scalar_one()
    )


def now_utc() -> datetime:
    return datetime.now(UTC)
