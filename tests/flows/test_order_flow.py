"""M3 流程用例：订单全链路、并发下单、幂等支付（03 的 [FLOW] 条目）。"""

from __future__ import annotations

import pytest

from tests.factories import make_listing
from tests.order_factories import order_payload

pytestmark = [pytest.mark.db, pytest.mark.redis]


def _publish(db_session, merchant, **overrides):
    return make_listing(db_session, merchant.id, status="online", **overrides)


def test_order_then_listing_disappears_then_cancel_restores(
    client, db_session, merchant, tenant_headers
) -> None:
    """下单 → 列表看不见该房源 → 取消 → 房源回 online 并重新可见。"""
    listing = _publish(db_session, merchant, title="流程房源")
    assert listing.id in [
        item["id"] for item in client.get("/api/v1/listings", params={"limit": 50}).json()["items"]
    ]

    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    assert listing.id not in [
        item["id"] for item in client.get("/api/v1/listings", params={"limit": 50}).json()["items"]
    ]

    client.post(f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers)
    db_session.refresh(listing)
    assert listing.status == "online"
    assert listing.id in [
        item["id"] for item in client.get("/api/v1/listings", params={"limit": 50}).json()["items"]
    ]


def test_full_order_lifecycle(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    """下单 → 支付 → 接单 → 完成，状态与流水对得上。"""
    listing = _publish(db_session, merchant, rent=320000, deposit=320000)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload(months=12)},
    ).json()

    pay = client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "lifecycle-1"},
    )
    assert pay.status_code == 200

    confirmed = client.post(
        f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers
    )
    assert confirmed.json()["status"] == "confirmed"
    db_session.refresh(listing)
    assert listing.status == "rented"

    done = client.post(f"/api/v1/orders/{order['id']}/complete", headers=merchant_headers)
    assert done.json()["status"] == "completed"

    detail = client.get(f"/api/v1/orders/{order['id']}", headers=tenant_headers).json()
    statuses = [log["to_status"] for log in detail["logs"]]
    for expected in ("pending", "confirmed", "completed"):
        assert expected in statuses
    assert [p["type"] for p in detail["payments"]] == ["pay"]


def test_pay_replay_three_times_single_row(
    client, db_session, merchant, tenant_headers
) -> None:
    """支付 → 重复调用三次 → 流水一条，订单状态不变。"""
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    headers = {**tenant_headers, "Idempotency-Key": "replay-key"}

    ids = set()
    for _ in range(4):
        resp = client.post(f"/api/v1/orders/{order['id']}/pay", headers=headers)
        assert resp.status_code == 200
        ids.add(resp.json()["id"])
    assert len(ids) == 1

    payments = client.get(
        f"/api/v1/orders/{order['id']}/payments", headers=tenant_headers
    ).json()["items"]
    assert len([p for p in payments if p["type"] == "pay"]) == 1

    detail = client.get(f"/api/v1/orders/{order['id']}", headers=tenant_headers).json()
    assert detail["status"] == "pending"


def test_merchant_order_list_only_contains_own_listing_orders(
    client, db_session, merchant, other_merchant, merchant_headers, tenant_headers
) -> None:
    mine = _publish(db_session, merchant, title="本店房源")
    theirs = _publish(db_session, other_merchant, title="别家房源")

    client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": mine.id, **order_payload()},
    )
    client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": theirs.id, **order_payload()},
    )

    listed = client.get("/api/v1/orders", headers=merchant_headers).json()["items"]
    listing_ids = {item["listing_id"] for item in listed}
    assert mine.id in listing_ids
    assert theirs.id not in listing_ids


def test_tenant_and_merchant_see_same_order(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    """同一订单租客与商家都能查到，字段一致、can_* 不同。"""
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    a = client.get(f"/api/v1/orders/{order['id']}", headers=tenant_headers).json()
    b = client.get(f"/api/v1/orders/{order['id']}", headers=merchant_headers).json()

    assert a["order_no"] == b["order_no"]
    assert a["status"] == b["status"]
    assert a["total_amount"] == b["total_amount"]
    assert a["can_cancel"] is True and b["can_confirm"] is True


def test_rejected_listing_can_be_ordered_again(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    """支付 → 拒单 → 退款一条 → 房源可被再次下单。"""
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "reject-flow"},
    )
    rejected = client.post(
        f"/api/v1/orders/{order['id']}/reject",
        headers=merchant_headers,
        json={"reason": "房东临时不出租"},
    )
    assert rejected.status_code == 200
    refunds = [p for p in rejected.json()["payments"] if p["type"] == "refund"]
    assert len(refunds) == 1

    db_session.refresh(listing)
    assert listing.status == "online"

    again = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    )
    assert again.status_code == 201
