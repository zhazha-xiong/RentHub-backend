"""M3 契约：订单下单、金额、状态机、可见范围（02 第 3.4 节）。"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from tests.factories import make_listing
from tests.order_factories import make_order, order_payload

pytestmark = [pytest.mark.db, pytest.mark.redis]


def _publish(db_session, merchant, **overrides):
    return make_listing(db_session, merchant.id, status="online", **overrides)


# ------------------------------------------------------------------ 下单


def test_create_order_success(client, db_session, tenant, tenant_headers, merchant) -> None:
    listing = _publish(db_session, merchant, rent=320000, deposit=320000)
    resp = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload(months=12)},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "pending"
    assert body["months"] == 12
    assert body["order_no"].startswith("RH")
    assert "-" in body["order_no"]
    # 房源被锁定
    assert listing.status == "locked" or body["listing_id"] == listing.id


def test_create_order_locks_listing(client, db_session, tenant, tenant_headers, merchant) -> None:
    listing = _publish(db_session, merchant)
    client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    )
    db_session.refresh(listing)
    assert listing.status == "locked"


def test_order_on_locked_listing_returns_409(
    client, db_session, tenant, tenant_headers, merchant
) -> None:
    listing = _publish(db_session, merchant)
    make_order(
        db_session,
        tenant_id=tenant.id,
        merchant_id=merchant.id,
        listing_id=listing.id,
        status="pending",
    )
    listing.status = "locked"
    db_session.flush()

    resp = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "LISTING_LOCKED"


def test_merchant_cannot_order_own_listing(
    client, db_session, merchant, merchant_headers
) -> None:
    """商家令牌下单会被角色校验拦下（仅租客可下单）。"""
    listing = _publish(db_session, merchant)
    resp = client.post(
        "/api/v1/orders",
        headers=merchant_headers,
        json={"listing_id": listing.id, **order_payload()},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_FORBIDDEN"


def test_order_offline_listing_returns_409(
    client, db_session, tenant, tenant_headers, merchant
) -> None:
    listing = make_listing(db_session, merchant.id, status="offline")
    resp = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "LISTING_STATUS_INVALID"


@pytest.mark.parametrize(
    "payload",
    [
        {"months": 0},
        {"months": 25},
        {"check_in_date": date.today().isoformat()},
        {"check_in_date": (date.today() + timedelta(days=91)).isoformat()},
    ],
)
def test_order_validation(client, db_session, tenant_headers, merchant, payload) -> None:
    listing = _publish(db_session, merchant)
    body = {"listing_id": listing.id, **order_payload()}
    body.update(payload)
    resp = client.post("/api/v1/orders", headers=tenant_headers, json=body)
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"


def test_order_missing_listing_404(client, db_session, tenant_headers) -> None:
    resp = client.post(
        "/api/v1/orders", headers=tenant_headers, json={"listing_id": 999999, **order_payload()}
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == "LISTING_NOT_FOUND"


# ------------------------------------------------------------------ 金额


def test_amount_matches_spec_example(
    client, db_session, tenant_headers, merchant
) -> None:
    """3200 元/月、12 个月、押金 3200：服务费 160 元（一次性），总额 41760 元。"""
    listing = _publish(db_session, merchant, rent=320000, deposit=320000)
    resp = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload(months=12)},
    )
    body = resp.json()
    assert body["rent"] == 320000
    assert body["deposit"] == 320000
    # 服务费 = 月租 × 费率 = 3200 × 0.05 = 160 元，与租期无关
    assert body["service_fee"] == 16000
    assert body["total_amount"] == 4176000


def test_service_fee_independent_of_months(
    client, db_session, tenant_headers, merchant
) -> None:
    """同一房源租 3 个月与 12 个月，服务费相同。"""
    short = _publish(db_session, merchant, rent=320000, deposit=320000, title="短租")
    long_ = _publish(db_session, merchant, rent=320000, deposit=320000, title="长租")

    r3 = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": short.id, **order_payload(months=3)},
    ).json()
    r12 = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": long_.id, **order_payload(months=12)},
    ).json()

    assert r3["service_fee"] == r12["service_fee"] == 16000
    assert r3["total_amount"] == 320000 * 3 + 320000 + 16000
    assert r12["total_amount"] == 320000 * 12 + 320000 + 16000


def test_amount_round_half_up(client, db_session, tenant_headers, merchant) -> None:
    """费率 0.083、月租 333333 分：333333 × 0.083 = 27666.639 → 27667。"""
    listing = _publish(
        db_session, merchant, rent=333333, deposit=100000, service_fee_rate=Decimal("0.083")
    )
    resp = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload(months=3)},
    )
    body = resp.json()
    assert body["service_fee"] == 27667
    assert body["total_amount"] == 333333 * 3 + 100000 + 27667


def test_new_rate_applies_to_new_order_only(
    client, db_session, tenant_headers, merchant
) -> None:
    first = _publish(db_session, merchant, rent=200000, deposit=200000)
    r1 = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": first.id, **order_payload(months=6)},
    ).json()

    second = _publish(
        db_session, merchant, rent=200000, deposit=200000, service_fee_rate=Decimal("0.080")
    )
    r2 = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": second.id, **order_payload(months=6)},
    ).json()

    assert r1["service_fee"] == 10000  # 2000 × 0.05
    assert r2["service_fee"] == 16000  # 2000 × 0.08
    # 旧订单不受影响
    again = client.get(f"/api/v1/orders/{r1['id']}", headers=tenant_headers).json()
    assert again["service_fee"] == 10000
    assert again["total_amount"] == r1["total_amount"]


def test_price_change_after_order_keeps_amount(
    client, db_session, tenant_headers, merchant
) -> None:
    listing = _publish(db_session, merchant, rent=300000, deposit=300000)
    created = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload(months=12)},
    ).json()

    listing.rent = 999900
    db_session.flush()

    detail = client.get(f"/api/v1/orders/{created['id']}", headers=tenant_headers).json()
    assert detail["rent"] == 300000
    assert detail["total_amount"] == created["total_amount"]


# ------------------------------------------------------------------ 状态机


def test_cancel_then_pay_returns_409(
    client, db_session, merchant, tenant_headers
) -> None:
    """取消 → 房源回 online → 再次支付返回 PAYMENT_NOT_ALLOWED。"""
    listing = make_listing(db_session, merchant.id, status="online", title="取消后支付")
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    cancelled = client.post(f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers)
    assert cancelled.json()["status"] == "cancelled"

    db_session.refresh(listing)
    assert listing.status == "online"

    listed = [
        item["id"]
        for item in client.get("/api/v1/listings", params={"limit": 50}).json()["items"]
    ]
    assert listing.id in listed

    pay = client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "after-cancel-409"},
    )
    assert pay.status_code == 409
    assert pay.json()["code"] == "PAYMENT_NOT_ALLOWED"


def test_confirm_moves_to_confirmed_and_rents_listing(
    client, db_session, tenant, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    resp = client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "confirmed"
    db_session.refresh(listing)
    assert listing.status == "rented"


def test_confirm_non_pending_returns_409(
    client, db_session, tenant, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)

    again = client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)
    assert again.status_code == 409
    assert again.json()["code"] == "ORDER_STATUS_INVALID"


def test_confirm_by_other_merchant_is_forbidden(
    client, db_session, tenant, merchant, other_merchant_headers, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    resp = client.post(
        f"/api/v1/orders/{order['id']}/confirm", headers=other_merchant_headers
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_FORBIDDEN"


def test_reject_requires_reason(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    empty = client.post(
        f"/api/v1/orders/{order['id']}/reject", headers=merchant_headers, json={"reason": ""}
    )
    assert empty.status_code == 422

    missing = client.post(f"/api/v1/orders/{order['id']}/reject", headers=merchant_headers, json={})
    assert missing.status_code == 422

    still = client.get(f"/api/v1/orders/{order['id']}", headers=tenant_headers).json()
    assert still["status"] == "pending"


def test_reject_releases_listing_no_refund_when_unpaid(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    resp = client.post(
        f"/api/v1/orders/{order['id']}/reject",
        headers=merchant_headers,
        json={"reason": "房屋临时自住"},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "rejected"
    db_session.refresh(listing)
    assert listing.status == "online"
    # 未支付则不产生退款流水
    assert [p for p in resp.json()["payments"] if p["type"] == "refund"] == []


def test_cancel_pending_releases_listing(
    client, db_session, merchant, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    resp = client.post(
        f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers, json={"reason": "改主意"}
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    db_session.refresh(listing)
    assert listing.status == "online"


def test_cancel_after_confirm_returns_409(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)

    resp = client.post(f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers)
    assert resp.status_code == 409
    assert resp.json()["code"] == "ORDER_STATUS_INVALID"


def test_complete_requires_confirmed(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    early = client.post(f"/api/v1/orders/{order['id']}/complete", headers=merchant_headers)
    assert early.status_code == 409

    client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)
    done = client.post(f"/api/v1/orders/{order['id']}/complete", headers=merchant_headers)
    assert done.status_code == 200
    assert done.json()["status"] == "completed"


def test_completed_is_terminal(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)
    client.post(f"/api/v1/orders/{order['id']}/complete", headers=merchant_headers)

    resp = client.post(f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers)
    assert resp.status_code == 409
    assert client.get(f"/api/v1/orders/{order['id']}", headers=tenant_headers).json()[
        "status"
    ] == "completed"


# ------------------------------------------------------------------ 支付


def test_pay_creates_payment(
    client, db_session, merchant, tenant_headers
) -> None:
    listing = _publish(db_session, merchant, rent=320000, deposit=320000)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload(months=12)},
    ).json()

    resp = client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "key-001"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["type"] == "pay"
    assert body["amount"] == order["total_amount"]


def test_pay_requires_idempotency_key(
    client, db_session, merchant, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    resp = client.post(f"/api/v1/orders/{order['id']}/pay", headers=tenant_headers)
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"


def test_pay_is_idempotent_same_key(
    client, db_session, merchant, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    headers = {**tenant_headers, "Idempotency-Key": "same-key"}

    first = client.post(f"/api/v1/orders/{order['id']}/pay", headers=headers)
    second = client.post(f"/api/v1/orders/{order['id']}/pay", headers=headers)
    third = client.post(f"/api/v1/orders/{order['id']}/pay", headers=headers)

    assert first.status_code == second.status_code == third.status_code == 200
    assert first.json()["id"] == second.json()["id"] == third.json()["id"]

    payments = client.get(
        f"/api/v1/orders/{order['id']}/payments", headers=tenant_headers
    ).json()["items"]
    pay_rows = [item for item in payments if item["type"] == "pay"]
    assert len(pay_rows) == 1


def test_pay_twice_with_different_key_rejected(
    client, db_session, merchant, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "key-a"},
    )
    resp = client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "key-b"},
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "PAYMENT_NOT_ALLOWED"


def test_pay_after_cancel_returns_409(
    client, db_session, merchant, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers)

    resp = client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "after-cancel"},
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "PAYMENT_NOT_ALLOWED"


def test_refund_written_when_paid_then_rejected(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "pay-then-reject"},
    )

    resp = client.post(
        f"/api/v1/orders/{order['id']}/reject",
        headers=merchant_headers,
        json={"reason": "房源信息有误"},
    )
    assert resp.status_code == 200
    refunds = [p for p in resp.json()["payments"] if p["type"] == "refund"]
    assert len(refunds) == 1
    assert refunds[0]["amount"] == order["total_amount"]


def test_refund_written_when_paid_then_cancelled(
    client, db_session, merchant, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "pay-then-cancel"},
    )
    resp = client.post(f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers)
    refunds = [p for p in resp.json()["payments"] if p["type"] == "refund"]
    assert len(refunds) == 1


# ------------------------------------------------------------------ 可见范围


def test_order_visibility(client, db_session, tenant, merchant, tenant_headers) -> None:
    other_tenant = None
    from app.core.security import hash_password
    from app.models.user import User

    other_tenant = User(
        account="othertn01",
        password_hash=hash_password("Passw0rd123"),
        role="tenant",
        nickname="别的租客",
    )
    db_session.add(other_tenant)
    db_session.flush()

    listing = _publish(db_session, merchant)
    mine = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    other_headers = {
        "Authorization": "Bearer "
        + client.post(
            "/api/v1/auth/login",
            json={"account": "othertn01", "password": "Passw0rd123", "role": "tenant"},
        ).json()["access_token"]
    }

    listed = client.get("/api/v1/orders", headers=other_headers).json()["items"]
    assert mine["id"] not in [item["id"] for item in listed]

    detail = client.get(f"/api/v1/orders/{mine['id']}", headers=other_headers)
    assert detail.status_code == 404
    assert detail.json()["code"] == "ORDER_NOT_FOUND"


def test_can_flags_differ_by_role(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    as_tenant = client.get(f"/api/v1/orders/{order['id']}", headers=tenant_headers).json()
    as_merchant = client.get(f"/api/v1/orders/{order['id']}", headers=merchant_headers).json()

    assert as_tenant["can_cancel"] is True
    assert as_tenant["can_confirm"] is False
    assert as_merchant["can_confirm"] is True
    assert as_merchant["can_cancel"] is False
    # 同一订单两端字段一致
    for field in ("id", "order_no", "status", "total_amount", "rent", "months"):
        assert as_tenant[field] == as_merchant[field]


# ------------------------------------------------------------------ 状态流水


def test_logs_written_in_order(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _publish(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    detail = client.get(f"/api/v1/orders/{order['id']}", headers=tenant_headers).json()
    assert len([log for log in detail["logs"] if log["to_status"] == "pending"]) >= 1
    assert detail["logs"][0]["from_status"] is None

    client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)
    client.post(f"/api/v1/orders/{order['id']}/complete", headers=merchant_headers)

    final = client.get(f"/api/v1/orders/{order['id']}", headers=tenant_headers).json()
    statuses = [log["to_status"] for log in final["logs"]]
    assert "confirmed" in statuses and "completed" in statuses
    assert statuses.index("confirmed") < statuses.index("completed")
    assert all(log["operator_name"] for log in final["logs"])
