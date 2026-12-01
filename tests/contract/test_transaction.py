"""事务原子性的两个用例（独立成文件，绕开请求级 mock 的限制）。

测试框架给每个请求套一层事务，mock 在请求内抛错时整个事务会被框架回滚，
断言「状态没变」会恒真，等于没测。这里改成：

- 在独立连接上直接调用 service 方法；
- 人为让事务中途抛错；
- 用另一条连接核对库里的状态确实没变。
"""

from __future__ import annotations

import pytest
from app.core.config import settings
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

pytestmark = [pytest.mark.db, pytest.mark.redis]


@pytest.fixture()
def standalone():
    engine = create_engine(settings.DATABASE_URL, pool_size=2)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session, engine
    finally:
        session.close()
        engine.dispose()


def _seed_online_listing(session, engine) -> tuple[int, int]:
    """在独立连接上建商家与在架房源。"""
    with engine.connect() as conn:
        merchant_id = conn.execute(
            text(
                "insert into users (account, password_hash, role, nickname) "
                "values (:acc, 'x', 'merchant', '原子性商家') returning id"
            ),
            {"acc": "atomic_mch"},
        ).scalar_one()
        listing_id = conn.execute(
            text(
                "insert into listings ("
                "merchant_id, title, region_code, address, rooms, area, rent_type, "
                "rent, deposit, available_date, status, published_at"
                ") values ("
                ":mid, '原子性房源', '210204', '原子路 1 号', 2, 88.5, 'whole', "
                "300000, 300000, current_date + 7, 'online', current_timestamp"
                ") returning id"
            ),
            {"mid": merchant_id},
        ).scalar_one()
        conn.commit()
    return int(merchant_id), int(listing_id)


def _cleanup(engine, merchant_id: int, listing_id: int) -> None:
    with engine.connect() as conn:
        conn.execute(text("delete from orders where listing_id = :lid"), {"lid": listing_id})
        conn.execute(
            text("delete from listing_images where listing_id = :lid"), {"lid": listing_id}
        )
        conn.execute(text("delete from listings where id = :lid"), {"lid": listing_id})
        conn.execute(text("delete from users where id = :mid"), {"mid": merchant_id})
        conn.commit()


def test_order_transaction_rolls_back_on_log_failure(standalone, monkeypatch) -> None:
    """下单过程中写状态流水失败 → 订单不落库、房源仍 online。"""
    from app.schemas.order import OrderCreateReq
    from app.services import order_service

    session, engine = standalone
    merchant_id, listing_id = _seed_online_listing(session, engine)

    def _boom(*args, **kwargs):
        raise RuntimeError("模拟写流水失败")

    monkeypatch.setattr(order_service.order_repo, "add_log", _boom)
    monkeypatch.setattr(
        order_service,
        "notification_hook",
        type("H", (), {"on_order_created": staticmethod(lambda *a, **k: None)}),
    )

    payload = OrderCreateReq.model_construct(
        listing_id=listing_id, months=12, check_in_date=__import__("datetime").date.today()
    )

    try:
        with pytest.raises(Exception):  # noqa: B017
            order_service.create_order(session, merchant_id, payload)
        session.rollback()

        with engine.connect() as conn:
            order_count = conn.execute(
                text("select count(*) from orders where listing_id = :lid"), {"lid": listing_id}
            ).scalar_one()
            status = conn.execute(
                text("select status from listings where id = :lid"), {"lid": listing_id}
            ).scalar_one()

        assert order_count == 0, "订单不应落库"
        assert status == "online", "房源应回滚到 online"
    finally:
        _cleanup(engine, merchant_id, listing_id)


def test_qualification_stays_pending_when_notify_fails(standalone, monkeypatch) -> None:
    """审核通过时写通知失败 → 资质仍 pending、审核流水不落库。"""
    from app.services import qualification_service

    session, engine = standalone

    with engine.connect() as conn:
        user_id = conn.execute(
            text(
                "insert into users (account, password_hash, role, nickname) "
                "values ('atomic_qual', 'x', 'merchant', '原子性商家2') returning id"
            )
        ).scalar_one()
        qual_id = conn.execute(
            text(
                "insert into merchant_qualifications "
                "(user_id, legal_name, status, submitted_at) "
                "values (:uid, '原子性主体', 'pending', current_timestamp) returning id"
            ),
            {"uid": user_id},
        ).scalar_one()
        conn.commit()

    def _boom(*args, **kwargs):
        raise RuntimeError("模拟写通知失败")

    monkeypatch.setattr(
        qualification_service.notification_hook, "on_qualification_approved", _boom
    )

    try:
        with pytest.raises(Exception):  # noqa: B017
            qualification_service.approve(session, int(qual_id), int(user_id))
        session.rollback()

        with engine.connect() as conn:
            status = conn.execute(
                text("select status from merchant_qualifications where id = :q"), {"q": qual_id}
            ).scalar_one()
            reviews = conn.execute(
                text("select count(*) from qualification_reviews where qualification_id = :q"),
                {"q": qual_id},
            ).scalar_one()

        assert status == "pending", "资质应保持 pending"
        assert reviews == 0, "审核流水不应落库"
    finally:
        with engine.connect() as conn:
            conn.execute(
                text("delete from qualification_reviews where qualification_id = :q"),
                {"q": qual_id},
            )
            conn.execute(
                text("delete from qualification_files where qualification_id = :q"),
                {"q": qual_id},
            )
            conn.execute(
                text("delete from merchant_qualifications where id = :q"), {"q": qual_id}
            )
            conn.execute(text("delete from users where id = :u"), {"u": user_id})
            conn.commit()
