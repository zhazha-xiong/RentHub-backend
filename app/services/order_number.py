"""订单号生成与金额计算（02 第 3.4 节口径）。

- 订单号：`RH + YYYYMMDD + '-' + 当日 6 位序列`，如 `RH20261201-000123`；
  序列按当日递增，靠 `uk_orders_no` 唯一索引兜住并发冲突，冲突时重取。
- 金额：`total = rent × months + deposit + service_fee`，
  其中 `service_fee = round_half_up(rent × rate × months)`，全程 `Decimal`，不在浮点上算钱。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.order import Order

ORDER_NO_PREFIX = "RH"
SEQ_WIDTH = 6
MAX_SEQ_RETRY = 3


def _business_date(now: datetime | None = None) -> date:
    """业务日期按东八区算，避免跨零点时段号串到前一天。"""
    moment = now or datetime.now(UTC)
    return (moment + timedelta(hours=8)).date()


def build_order_no(business_day: date, seq: int) -> str:
    return f"{ORDER_NO_PREFIX}{business_day.strftime('%Y%m%d')}-{seq:0{SEQ_WIDTH}d}"


def _next_seq(db: Session, prefix: str) -> int:
    """取当日已用的最大序列 + 1。并发下靠唯一索引兜底重试。"""
    stmt = (
        select(Order.order_no)
        .where(Order.order_no.like(f"{prefix}%"))
        .order_by(Order.order_no.desc())
        .limit(1)
    )
    latest = db.execute(stmt).scalar_one_or_none()
    if latest is None:
        return 1
    try:
        return int(latest.rsplit("-", 1)[1]) + 1
    except (IndexError, ValueError):
        return 1


def next_order_no(db: Session, now: datetime | None = None) -> str:
    """生成下一个订单号。这里只负责算号，唯一性由插入时的索引兜。"""
    business_day = _business_date(now)
    prefix = f"{ORDER_NO_PREFIX}{business_day.strftime('%Y%m%d')}-"
    return build_order_no(business_day, _next_seq(db, prefix))


def insert_with_order_no(db: Session, order: Order, now: datetime | None = None) -> Order:
    """插入订单，订单号冲突时重取序列重试，最多 MAX_SEQ_RETRY 次。"""
    business_day = _business_date(now)
    prefix = f"{ORDER_NO_PREFIX}{business_day.strftime('%Y%m%d')}-"
    last_error: IntegrityError | None = None
    for _ in range(MAX_SEQ_RETRY):
        order.order_no = build_order_no(business_day, _next_seq(db, prefix))
        savepoint = db.begin_nested()
        try:
            db.add(order)
            db.flush()
            savepoint.commit()
            return order
        except IntegrityError as exc:
            # 唯一索引冲突会让 PG 事务进入 aborted 态，必须回滚到 SAVEPOINT 才能继续
            savepoint.rollback()
            db.expunge(order)
            last_error = exc
            continue
    raise RuntimeError("订单号生成失败：连续冲突，请重试") from last_error


# ------------------------------------------------------------------ 金额


def to_cents(value: int | str | Decimal) -> Decimal:
    return Decimal(value)


def service_fee_for(rent: int, rate: Decimal, months: int = 1) -> int:
    """服务费 = 月租 × 费率，一次性收取。

    服务费与租期无关：它是平台的单次撮合费用，按当月租金收取。
    `months` 参数只为兼容旧调用签名保留，不参与计算。
    """
    raw = Decimal(rent) * Decimal(rate)
    return int(raw.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def total_for(rent: int, months: int, deposit: int, service_fee: int) -> int:
    return rent * months + deposit + service_fee


def amount_breakdown(rent: int, rate: Decimal, months: int, deposit: int) -> dict[str, int]:
    """一次算全四项，保证 service_fee 与 total 口径一致。

    - service_fee = round_half_up(rent × rate)，一次性，不乘月数；
    - total_amount = rent × months + deposit + service_fee。
    """
    fee = service_fee_for(rent, rate)
    return {
        "rent": rent,
        "months": months,
        "deposit": deposit,
        "service_fee": fee,
        "total_amount": total_for(rent, months, deposit, fee),
    }
