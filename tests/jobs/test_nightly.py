"""M6 定时任务测试：价格统计、超期清理与任务幂等。

只验任务函数本身，不启动 APScheduler。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from app.services import jobs

from tests.factories import make_listing
from tests.order_factories import make_order

pytestmark = [pytest.mark.db, pytest.mark.redis]


# ------------------------------------------------------------------ 价格统计


def test_price_stats_groups_by_region_rooms_area(
    db_session, merchant, redis_clean
) -> None:
    for index in range(20):
        make_listing(
            db_session,
            merchant.id,
            status="online",
            region_code="210204",
            rooms=2,
            area=Decimal("80.0"),
            rent=300000 + index * 1000,
        )
    db_session.flush()

    result = jobs.compute_price_stats(db_session)
    assert result["groups"] >= 1

    from app.repositories import ai_repo

    stat = ai_repo.latest_stat(
        db_session,
        region_code="210204",
        rooms=2,
        area_bucket="70-90",
        rent_type="whole",
    )
    assert stat is not None
    assert stat.sample_count == 20
    assert stat.p25 <= stat.p50 <= stat.p75


def test_price_stats_idempotent_same_day(db_session, merchant, redis_clean) -> None:
    """同一天重复跑：行数不变、分位值更新。"""
    for index in range(10):
        make_listing(
            db_session,
            merchant.id,
            status="online",
            region_code="210204",
            rooms=2,
            area=Decimal("80.0"),
            rent=300000 + index * 1000,
        )
    db_session.flush()

    jobs.compute_price_stats(db_session)
    first = _count_stats(db_session)
    jobs.compute_price_stats(db_session)
    second = _count_stats(db_session)

    assert first == second, "同一分组同一天重复执行不应新增行"


def test_price_stats_separates_whole_and_shared(db_session, merchant, redis_clean) -> None:
    """整租与合租各一行，互不覆盖。"""
    for index in range(6):
        make_listing(
            db_session,
            merchant.id,
            status="online",
            region_code="210204",
            rooms=2,
            area=Decimal("80.0"),
            rent_type="whole",
            rent=300000 + index * 1000,
        )
    for index in range(6):
        make_listing(
            db_session,
            merchant.id,
            status="online",
            region_code="210204",
            rooms=2,
            area=Decimal("80.0"),
            rent_type="shared",
            rent=150000 + index * 1000,
        )
    db_session.flush()

    jobs.compute_price_stats(db_session)

    from app.repositories import ai_repo

    whole = ai_repo.latest_stat(
        db_session,
        region_code="210204",
        rooms=2,
        area_bucket="70-90",
        rent_type="whole",
    )
    shared = ai_repo.latest_stat(
        db_session,
        region_code="210204",
        rooms=2,
        area_bucket="70-90",
        rent_type="shared",
    )
    assert whole is not None and shared is not None
    assert whole.p50 > shared.p50


def test_price_stats_new_day_inserts_new_row(db_session, merchant, redis_clean) -> None:
    """换一天再跑，新增一行而不是覆盖昨天那行。"""
    for index in range(6):
        make_listing(
            db_session,
            merchant.id,
            status="online",
            region_code="210204",
            rooms=2,
            area=Decimal("80.0"),
            rent=300000 + index * 1000,
        )
    db_session.flush()

    yesterday = date.today() - timedelta(days=1)
    jobs.compute_price_stats(db_session, today=yesterday)
    before = _count_stats(db_session)

    jobs.compute_price_stats(db_session, today=date.today())
    after = _count_stats(db_session)

    assert after == before + 1


def test_price_stats_ignores_offline(db_session, merchant, redis_clean) -> None:
    make_listing(
        db_session,
        merchant.id,
        status="offline",
        region_code="210204",
        rooms=3,
        area=Decimal("100.0"),
    )
    db_session.flush()
    jobs.compute_price_stats(db_session)

    from app.repositories import ai_repo

    stat = ai_repo.latest_stat(
        db_session,
        region_code="210204",
        rooms=3,
        area_bucket="90-120",
        rent_type="whole",
    )
    assert stat is None


def test_stats_read_by_price_reference(client, db_session, merchant, merchant_headers, redis_clean):
    """统计结果能被 /ai/price-reference 读到。"""
    for index in range(8):
        make_listing(
            db_session,
            merchant.id,
            status="online",
            region_code="210204",
            rooms=2,
            area=Decimal("80.0"),
            rent=300000 + index * 1000,
        )
    db_session.flush()
    jobs.compute_price_stats(db_session)

    resp = client.post(
        "/api/v1/ai/price-reference",
        headers=merchant_headers,
        json={"region_code": "210204", "rooms": 2, "area": 80},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["sample_count"] == 8
    assert body["relaxed"] is False


# ------------------------------------------------------------------ 超期清理


def test_cleanup_cancels_overdue_pending(db_session, merchant, tenant, redis_clean) -> None:
    listing = make_listing(db_session, merchant.id, status="locked")
    order = make_order(
        db_session,
        tenant_id=tenant.id,
        merchant_id=merchant.id,
        listing_id=listing.id,
        status="pending",
        created_at=datetime.now(UTC) - timedelta(hours=25),
    )
    db_session.flush()

    result = jobs.cleanup_overdue_orders(db_session)
    assert result["cancelled"] == 1

    db_session.refresh(order)
    assert order.status == "cancelled"
    db_session.refresh(listing)
    assert listing.status == "online"


def test_cleanup_skips_recent_pending(db_session, merchant, tenant, redis_clean) -> None:
    listing = make_listing(db_session, merchant.id, status="locked")
    order = make_order(
        db_session,
        tenant_id=tenant.id,
        merchant_id=merchant.id,
        listing_id=listing.id,
        status="pending",
        created_at=datetime.now(UTC) - timedelta(hours=2),
    )
    db_session.flush()

    result = jobs.cleanup_overdue_orders(db_session)
    assert result["cancelled"] == 0
    db_session.refresh(order)
    assert order.status == "pending"


def test_cleanup_refunds_paid_and_notifies(db_session, merchant, tenant, redis_clean) -> None:
    listing = make_listing(db_session, merchant.id, status="locked")
    order = make_order(
        db_session,
        tenant_id=tenant.id,
        merchant_id=merchant.id,
        listing_id=listing.id,
        status="pending",
        created_at=datetime.now(UTC) - timedelta(hours=30),
    )
    from tests.order_factories import make_payment

    make_payment(db_session, order_id=order.id, amount=order.total_amount)
    db_session.flush()

    result = jobs.cleanup_overdue_orders(db_session)
    assert result["cancelled"] == 1
    assert result["refunded"] == 1

    from app.repositories import notification_repo, order_repo

    payments = order_repo.payments_of(db_session, order.id)
    assert len([item for item in payments if item.type == "refund"]) == 1

    notices = notification_repo.list_page(db_session, user_id=tenant.id, limit=20)
    titles = [item.title for item in notices]
    assert "退款已发起" in titles
    assert "订单已超时取消" in titles


def test_cleanup_twice_only_one_refund(db_session, merchant, tenant, redis_clean) -> None:
    """连跑两次清理，退款流水只有一条。"""
    listing = make_listing(db_session, merchant.id, status="locked")
    order = make_order(
        db_session,
        tenant_id=tenant.id,
        merchant_id=merchant.id,
        listing_id=listing.id,
        status="pending",
        created_at=datetime.now(UTC) - timedelta(hours=30),
    )
    from tests.order_factories import make_payment

    make_payment(db_session, order_id=order.id, amount=order.total_amount)
    db_session.flush()

    jobs.cleanup_overdue_orders(db_session)
    second = jobs.cleanup_overdue_orders(db_session)
    assert second["cancelled"] == 0

    from app.repositories import order_repo

    payments = order_repo.payments_of(db_session, order.id)
    assert len([item for item in payments if item.type == "refund"]) == 1


# ------------------------------------------------------------------ 任务锁与整体


def test_run_nightly_skipped_when_locked(db_session, redis_clean) -> None:
    """第二个实例抢不到锁时直接跳过。"""
    from app.core import cache

    cache.set_with_ttl("job:nightly:lock", "1", 60)
    result = jobs.run_nightly(db_session)
    assert result["status"] == "skipped"
    cache.delete("job:nightly:lock")


def test_run_nightly_runs_twice_stable(db_session, merchant, redis_clean) -> None:
    for index in range(6):
        make_listing(
            db_session,
            merchant.id,
            status="online",
            region_code="210204",
            rooms=2,
            area=Decimal("80.0"),
            rent=300000 + index * 1000,
        )
    db_session.flush()

    first = jobs.run_nightly(db_session)
    assert first["status"] == "ok"
    rows_after_first = _count_stats(db_session)

    second = jobs.run_nightly(db_session)
    assert second["status"] == "ok"
    assert _count_stats(db_session) == rows_after_first, "重跑不应新增行"


def _count_stats(db_session) -> int:
    from app.models.ai import PriceStat
    from sqlalchemy import func, select

    return int(
        db_session.execute(select(func.count()).select_from(PriceStat)).scalar_one()
    )
