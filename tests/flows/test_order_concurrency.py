"""M3 并发验证：用独立连接造数据、独立连接抢锁，绕开测试事务。

测试框架给每个用例套了一层外层事务（结束回滚），service 里的 commit 只提交到
SAVEPOINT，对独立连接不可见。所以并发相关的用例必须完全在测试事务之外做：

- 用独立连接插入商家与该商家的一条 online 房源；
- 两个并发连接同时做「带状态条件的 UPDATE」，只有一次受影响行数为 1；
- 结束前用独立连接清理掉造的数据。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from app.core.config import settings
from sqlalchemy import create_engine, text

pytestmark = [pytest.mark.db]


@pytest.fixture()
def standalone_engine():
    engine = create_engine(settings.DATABASE_URL, pool_size=3)
    yield engine
    engine.dispose()


def _seed_listing(engine) -> tuple[int, int]:
    """在测试事务之外插入一个商家和一条 online 房源，返回 (merchant_id, listing_id)。"""
    with engine.connect() as conn:
        merchant_id = conn.execute(
            text(
                "insert into users (account, password_hash, role, nickname) "
                "values (:acc, 'x', 'merchant', '并发商家') returning id"
            ),
            {"acc": "concmch01"},
        ).scalar_one()
        listing_id = conn.execute(
            text(
                "insert into listings ("
                "merchant_id, title, region_code, address, rooms, area, rent_type, "
                "rent, deposit, available_date, status, published_at"
                ") values ("
                ":mid, '并发房源', '210204', '并发路 1 号', 2, 88.5, 'whole', "
                "300000, 300000, current_date + 7, 'online', current_timestamp"
                ") returning id"
            ),
            {"mid": merchant_id},
        ).scalar_one()
        conn.commit()
    return int(merchant_id), int(listing_id)


def _cleanup(engine, merchant_id: int, listing_id: int) -> None:
    with engine.connect() as conn:
        conn.execute(
            text("delete from listing_images where listing_id = :lid"), {"lid": listing_id}
        )
        conn.execute(text("delete from listings where id = :lid"), {"lid": listing_id})
        conn.execute(text("delete from users where id = :mid"), {"mid": merchant_id})
        conn.commit()


def test_concurrent_lock_only_one_wins(standalone_engine) -> None:
    """两个连接同时把同一房源从 online 抢成 locked，只有一个成功。"""
    merchant_id, listing_id = _seed_listing(standalone_engine)

    def _grab() -> int:
        with standalone_engine.connect() as conn:
            result = conn.execute(
                text(
                    "update listings set status = 'locked' "
                    "where id = :lid and status = 'online' and deleted_at is null"
                ),
                {"lid": listing_id},
            )
            conn.commit()
            return int(result.rowcount or 0)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(_grab) for _ in range(2)]
            rowcounts = [future.result() for future in futures]
    finally:
        _cleanup(standalone_engine, merchant_id, listing_id)

    assert sum(rowcounts) == 1, f"并发抢占应只有一次成功，实际 {rowcounts}"
    assert sorted(rowcounts) == [0, 1]


def test_concurrent_order_no_duplicate_rows(standalone_engine) -> None:
    """并发下单不会产生两张有效订单：抢锁失败的一方什么都写不进去。"""
    merchant_id, listing_id = _seed_listing(standalone_engine)

    def _order(index: int) -> bool:
        """模拟下单事务：抢锁成功才写订单，失败直接返回。"""
        with standalone_engine.begin() as conn:
            grabbed = conn.execute(
                text(
                    "update listings set status = 'locked' "
                    "where id = :lid and status = 'online' and deleted_at is null"
                ),
                {"lid": listing_id},
            ).rowcount
            if not grabbed:
                return False
            conn.execute(
                text(
                    "insert into orders ("
                    "order_no, tenant_id, merchant_id, listing_id, snapshot, rent, months, "
                    "deposit, service_fee, total_amount, contact_phone, status, check_in_date"
                    ") values ("
                    ":no, :mid, :mid, :lid, '{}', 300000, 12, 300000, 15000, 4035000, "
                    "'13800138000', 'pending', current_date + 10"
                    ")"
                ),
                {"no": f"RH20261201-{index:06d}", "mid": merchant_id, "lid": listing_id},
            )
            return True

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(_order, index) for index in range(2)]
            results = [future.result() for future in futures]

        with standalone_engine.connect() as conn:
            order_count = conn.execute(
                text("select count(*) from orders where listing_id = :lid"),
                {"lid": listing_id},
            ).scalar_one()
    finally:
        with standalone_engine.connect() as conn:
            conn.execute(text("delete from orders where listing_id = :lid"), {"lid": listing_id})
            conn.commit()
        _cleanup(standalone_engine, merchant_id, listing_id)

    assert results.count(True) == 1, f"应只有一个下单成功，实际 {results}"
    assert order_count == 1
