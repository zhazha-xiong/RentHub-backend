"""M6 契约：站内通知的列表、已读与业务触发（02 第 3.7 节）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.factories import make_listing
from tests.order_factories import order_payload

pytestmark = [pytest.mark.db, pytest.mark.redis]


def _notifications(client, headers, **params):
    resp = client.get("/api/v1/notifications", headers=headers, params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ------------------------------------------------------------------ 列表


def test_list_returns_items_and_cursor(
    client, db_session, tenant_headers
) -> None:
    body = _notifications(client, tenant_headers)
    assert set(body) == {"items", "next_cursor", "unread_count"}
    assert body["items"] == []


def test_list_ordered_by_time_desc(client, db_session, tenant, tenant_headers) -> None:
    from app.repositories import notification_repo

    base = datetime.now(UTC)
    for index in range(3):
        notification_repo.add(
            db_session,
            user_id=tenant.id,
            type_="system",
            title=f"通知{index}",
            body=f"正文{index}",
        )
    db_session.flush()
    # 显式拉开时间，避免同一秒内排序不稳定
    rows = notification_repo.list_page(db_session, user_id=tenant.id, limit=10)
    for offset, row in enumerate(sorted(rows, key=lambda item: item.id)):
        row.created_at = base + timedelta(seconds=offset)
    db_session.flush()

    items = _notifications(client, tenant_headers)["items"]
    assert len(items) == 3
    assert items[0]["title"] == "通知2"
    assert items[-1]["title"] == "通知0"


def test_filter_unread_only(client, db_session, tenant, tenant_headers) -> None:
    from app.repositories import notification_repo

    first = notification_repo.add(
        db_session, user_id=tenant.id, type_="system", title="未读", body="x"
    )
    second = notification_repo.add(
        db_session, user_id=tenant.id, type_="system", title="已读", body="x"
    )
    db_session.flush()
    second.is_read = True
    db_session.flush()

    unread = _notifications(client, tenant_headers, is_read="false")["items"]
    assert [item["title"] for item in unread] == ["未读"]
    assert unread[0]["id"] == first.id


def test_list_requires_login(client) -> None:
    assert client.get("/api/v1/notifications").status_code == 401


def test_other_user_cannot_see_notifications(
    client, db_session, tenant, make_user, redis_ready
) -> None:
    from app.repositories import notification_repo

    notification_repo.add(
        db_session, user_id=tenant.id, type_="system", title="私有", body="x"
    )
    db_session.flush()

    other = make_user("tenant")
    login = client.post(
        "/api/v1/auth/login",
        json={"account": other.account, "password": "Passw0rd123", "role": "tenant"},
    ).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    assert _notifications(client, headers)["items"] == []


# ------------------------------------------------------------------ 已读


def test_mark_one_read_is_idempotent(client, db_session, tenant, tenant_headers) -> None:
    from app.repositories import notification_repo

    row = notification_repo.add(
        db_session, user_id=tenant.id, type_="system", title="待读", body="x"
    )
    db_session.flush()

    first = client.post(f"/api/v1/notifications/{row.id}/read", headers=tenant_headers)
    second = client.post(f"/api/v1/notifications/{row.id}/read", headers=tenant_headers)
    assert first.status_code == 204
    assert second.status_code == 204

    assert _notifications(client, tenant_headers)["unread_count"] == 0


def test_mark_read_missing_returns_404(client, tenant_headers) -> None:
    resp = client.post("/api/v1/notifications/999999/read", headers=tenant_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == "NOT_FOUND"


def test_mark_other_user_notification_returns_404(
    client, db_session, tenant, make_user, redis_ready
) -> None:
    from app.repositories import notification_repo

    row = notification_repo.add(
        db_session, user_id=tenant.id, type_="system", title="别人的", body="x"
    )
    db_session.flush()

    other = make_user("tenant")
    login = client.post(
        "/api/v1/auth/login",
        json={"account": other.account, "password": "Passw0rd123", "role": "tenant"},
    ).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}

    resp = client.post(f"/api/v1/notifications/{row.id}/read", headers=headers)
    assert resp.status_code == 404


def test_read_all_clears_unread(client, db_session, tenant, tenant_headers) -> None:
    from app.repositories import notification_repo

    for index in range(3):
        notification_repo.add(
            db_session, user_id=tenant.id, type_="system", title=f"n{index}", body="x"
        )
    db_session.flush()
    assert _notifications(client, tenant_headers)["unread_count"] == 3

    resp = client.post("/api/v1/notifications/read-all", headers=tenant_headers)
    assert resp.status_code == 204
    assert _notifications(client, tenant_headers)["unread_count"] == 0


def test_unread_flow_three_to_zero(client, db_session, tenant, tenant_headers) -> None:
    """三条未读 → 单条已读 → 未读 2 → 全部已读 → 未读 0。"""
    from app.repositories import notification_repo

    rows = [
        notification_repo.add(
            db_session, user_id=tenant.id, type_="system", title=f"n{index}", body="x"
        )
        for index in range(3)
    ]
    db_session.flush()

    assert _notifications(client, tenant_headers)["unread_count"] == 3
    client.post(f"/api/v1/notifications/{rows[0].id}/read", headers=tenant_headers)
    assert _notifications(client, tenant_headers)["unread_count"] == 2
    client.post("/api/v1/notifications/read-all", headers=tenant_headers)
    assert _notifications(client, tenant_headers)["unread_count"] == 0


# ------------------------------------------------------------------ 业务触发


def _setup_listing(db_session, merchant):
    return make_listing(db_session, merchant.id, status="online", title="通知房源")


def test_order_created_notifies_merchant(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _setup_listing(db_session, merchant)
    client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    )
    items = _notifications(client, merchant_headers)["items"]
    titles = [item["title"] for item in items]
    assert "收到新订单" in titles
    created = next(item for item in items if item["title"] == "收到新订单")
    assert created["type"] == "order"
    assert created["target_type"] == "order"


def test_confirm_notifies_tenant(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _setup_listing(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)

    items = _notifications(client, tenant_headers)["items"]
    confirmed = next(item for item in items if item["title"] == "商家已接单")
    assert confirmed["type"] == "order"
    assert confirmed["target_id"] == order["id"]


def test_reject_notifies_tenant_with_reason(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _setup_listing(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    reason = "房源已出租给他人"
    client.post(
        f"/api/v1/orders/{order['id']}/reject",
        headers=merchant_headers,
        json={"reason": reason},
    )

    items = _notifications(client, tenant_headers)["items"]
    rejected = next(item for item in items if item["title"] == "商家已拒绝订单")
    assert reason in rejected["body"]


def test_pay_and_refund_notify(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = _setup_listing(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "noti-pay"},
    )
    client.post(f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers)

    tenant_titles = [item["title"] for item in _notifications(client, tenant_headers)["items"]]
    assert "退款已发起" in tenant_titles

    merchant_titles = [
        item["title"] for item in _notifications(client, merchant_headers)["items"]
    ]
    assert "订单已支付" in merchant_titles
    assert "订单已取消" in merchant_titles


def test_qualification_notifications(
    client, db_session, unverified_merchant, unverified_headers, admin_headers
) -> None:
    from app.repositories import qualification_repo

    client.post(
        "/api/v1/merchant/qualification",
        headers=unverified_headers,
        json={
            "legal_name": "测试主体",
            "files": [{"object_key": "qualifications/1/a.jpg", "file_name": "a.jpg"}],
        },
    )
    record = qualification_repo.get_by_user(db_session, unverified_merchant.id)

    reason = "营业执照照片模糊，请重新上传清晰版"
    client.post(
        f"/api/v1/admin/qualifications/{record.id}/reject",
        headers=admin_headers,
        json={"reason": reason},
    )

    items = _notifications(client, unverified_headers)["items"]
    rejected = next(item for item in items if item["title"] == "资质审核未通过")
    assert reason in rejected["body"]
    assert rejected["type"] == "system"


def test_admin_offline_notifies_merchant(
    client, db_session, merchant, merchant_headers, admin_headers
) -> None:
    listing = _setup_listing(db_session, merchant)
    reason = "信息与实拍不符"
    client.post(
        f"/api/v1/admin/listings/{listing.id}/offline",
        headers=admin_headers,
        json={"reason": reason},
    )

    items = _notifications(client, merchant_headers)["items"]
    offline = next(item for item in items if item["title"] == "房源被强制下架")
    assert reason in offline["body"]
    assert offline["type"] == "listing"
    assert offline["target_id"] == listing.id


def test_disable_user_notifies(
    client, db_session, merchant, merchant_headers, admin_headers
) -> None:
    """禁用通知写进库；但被禁用后令牌已失效，只能用库视角核对。"""
    from app.repositories import notification_repo

    client.post(f"/api/v1/admin/users/{merchant.id}/disable", headers=admin_headers)

    rows = notification_repo.list_page(db_session, user_id=merchant.id, limit=20)
    titles = [item.title for item in rows]
    assert "账号已被停用" in titles


def test_full_lifecycle_notification_count(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    """下单→支付→接单→完成，租客收到的通知条数与对应动作一致。"""
    listing = _setup_listing(db_session, merchant)
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)
    client.post(f"/api/v1/orders/{order['id']}/complete", headers=merchant_headers)

    titles = [item["title"] for item in _notifications(client, tenant_headers)["items"]]
    # 租客侧只有「接单」与「完成」两条
    assert titles.count("商家已接单") == 1
    assert titles.count("订单已完成") == 1
    assert len(titles) == 2
