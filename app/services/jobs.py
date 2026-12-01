"""夜间任务：价格统计与超期订单清理（01 号文档 M6）。

幂等与并发：
- 用 Redis `SET NX EX` 抢锁，抢不到直接返回 `skipped`，第二个实例不做任何事；
- 价格统计按 `(region_code, rooms, area_bucket, rent_type, stat_date)` upsert，
  同一天重复跑只覆盖同一行，行数不变；
- 超期清理只处理 `pending` 且 `created_at` 超过 24 小时的订单，已处理的不会重复退款。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import cache
from app.models.listing import Listing
from app.models.order import Order
from app.repositories import ai_repo, order_repo
from app.services import notification_hook

#: 超期阈值
OVERDUE_HOURS = 24
#: 统计窗口：近 30 天
STATS_WINDOW_DAYS = 30
#: 锁的 TTL，防止进程崩溃后锁不释放
LOCK_TTL_SECONDS = 600

_LOCK_KEY = "job:nightly:lock"

#: 面积段，与 ai_price 保持一致
AREA_BUCKETS: tuple[tuple[str, float, float | None], ...] = (
    ("0-50", 0.0, 50.0),
    ("50-70", 50.0, 70.0),
    ("70-90", 70.0, 90.0),
    ("90-120", 90.0, 120.0),
    ("120+", 120.0, None),
)


def area_bucket_for(area: float) -> str:
    for name, low, high in AREA_BUCKETS:
        if area >= low and (high is None or area < high):
            return name
    return "120+"


def _acquire_lock() -> bool:
    """抢夜间任务锁，抢到返回 True。"""
    return bool(cache.get_client().set(_LOCK_KEY, "1", nx=True, ex=LOCK_TTL_SECONDS))


def _release_lock() -> None:
    cache.delete(_LOCK_KEY)


def _percentile(values: list[int], ratio: float) -> int:
    """线性插值分位数，输入已排序。"""
    if not values:
        return 0
    if len(values) == 1:
        return values[0]
    position = (len(values) - 1) * ratio
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    weight = position - lower
    return int(round(values[lower] * (1 - weight) + values[upper] * weight))


def compute_price_stats(db: Session, *, today: date | None = None) -> dict[str, Any]:
    """按 区域 × 室数 × 面积段 × 租赁类型 聚合近 30 天在架房源并 upsert。

    在架口径：`status = 'online'` 且未软删除；时间窗口按 `published_at` 取近 30 天
    （未上架过的按创建时间兜底）。
    """
    stat_date = today or date.today()
    window_start = datetime.now(UTC) - timedelta(days=STATS_WINDOW_DAYS)

    rows = list(
        db.execute(
            select(Listing).where(
                Listing.deleted_at.is_(None),
                Listing.status == "online",
                (Listing.published_at.is_(None)) | (Listing.published_at >= window_start),
            )
        ).scalars()
    )

    grouped: dict[tuple[str, int, str, str], list[int]] = {}
    for item in rows:
        key = (
            item.region_code,
            item.rooms,
            area_bucket_for(float(item.area)),
            item.rent_type,
        )
        grouped.setdefault(key, []).append(item.rent)

    written = 0
    for (region_code, rooms, bucket, rent_type), rents in grouped.items():
        rents.sort()
        ai_repo.upsert_stat(
            db,
            region_code=region_code,
            rooms=rooms,
            area_bucket=bucket,
            rent_type=rent_type,
            stat_date=stat_date,
            sample_count=len(rents),
            p25=_percentile(rents, 0.25),
            p50=_percentile(rents, 0.50),
            p75=_percentile(rents, 0.75),
        )
        written += 1

    db.commit()
    return {
        "groups": written,
        "listings": len(rows),
        "stat_date": stat_date.isoformat(),
    }


def cleanup_overdue_orders(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """把 `pending` 超过 24 小时的订单自动取消、释放房源、已支付则退款并通知。"""
    moment = now or datetime.now(UTC)
    cutoff = moment - timedelta(hours=OVERDUE_HOURS)

    overdue = order_repo.pending_older_than(db, cutoff)
    cancelled = 0
    refunded = 0

    for order in overdue:
        changed = order_repo.locked_status_update(
            db,
            order.id,
            "pending",
            "cancelled",
            reason="超时未接单，系统自动取消",
            closed_at=moment,
        )
        if not changed:
            continue
        cancelled += 1

        # 释放房源
        from app.repositories import listing_repo

        listing_repo.unlock_listing(db, order.listing_id)

        # 已支付才退款，且已有退款不重复写
        paid = order_repo.successful_pay(db, order.id)
        if paid is not None and not order_repo.refund_exists(db, order.id):
            order_repo.add_payment(
                db,
                order_id=order.id,
                type_="refund",
                amount=paid.amount,
                trade_no=f"RF{order.order_no}-{paid.id}",
                parent_payment_id=paid.id,
            )
            refunded += 1
            notification_hook.on_refund_issued(db, order, paid.amount)

        order_repo.add_log(
            db,
            order_id=order.id,
            from_status="pending",
            to_status="cancelled",
            operator_id=None,
            operator_type="system",
            reason="超时未接单，系统自动取消",
        )
        # 超时取消要通知双方
        notification_hook.on_order_cancelled(db, order, "超时未接单，系统自动取消")
        _notify_tenant_timeout(db, order)

    db.commit()
    return {"cancelled": cancelled, "refunded": refunded, "scanned": len(overdue)}


def _notify_tenant_timeout(db: Session, order: Order) -> None:
    from app.services import notification_service

    notification_service.notify(
        db,
        order.tenant_id,
        "order",
        "订单已超时取消",
        f"订单 {order.order_no} 超过 24 小时未接单，已自动取消。",
        ("order", order.id),
    )


def run_nightly(
    db: Session,
    *,
    task: Callable[[Session], dict[str, Any]] | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """带抢锁的夜间任务入口。抢不到锁返回 skipped。"""
    if not _acquire_lock():
        return {"status": "skipped", "reason": "另一个实例正在执行"}

    try:
        stats = compute_price_stats(db, today=today)
        cleanup = cleanup_overdue_orders(db)
        if task is not None:
            task(db)
        return {"status": "ok", "price_stats": stats, "cleanup": cleanup}
    finally:
        _release_lock()


def run_price_stats_only(db: Session, *, today: date | None = None) -> dict[str, Any]:
    if not _acquire_lock():
        return {"status": "skipped"}
    try:
        return {"status": "ok", "price_stats": compute_price_stats(db, today=today)}
    finally:
        _release_lock()


def run_cleanup_only(db: Session) -> dict[str, Any]:
    if not _acquire_lock():
        return {"status": "skipped"}
    try:
        return {"status": "ok", "cleanup": cleanup_overdue_orders(db)}
    finally:
        _release_lock()
