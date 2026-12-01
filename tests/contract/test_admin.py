"""契约变更：房源软删除、管理员处置（下架、禁用/启用）。"""

from __future__ import annotations

import pytest

from tests.factories import make_listing
from tests.order_factories import order_payload

pytestmark = [pytest.mark.db, pytest.mark.redis]


# ------------------------------------------------------------------ 软删除


def test_delete_listing_soft_deletes(client, db_session, merchant, merchant_headers) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    resp = client.delete(f"/api/v1/listings/{listing.id}", headers=merchant_headers)
    assert resp.status_code == 204, resp.text

    assert client.get(f"/api/v1/listings/{listing.id}").status_code == 404
    items = client.get("/api/v1/listings", params={"limit": 50}).json()["items"]
    assert listing.id not in [item["id"] for item in items]

    db_session.refresh(listing)
    assert listing.deleted_at is not None


def test_deleted_listing_keeps_order_snapshot(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    """删除房源后历史订单仍能查到快照。"""
    listing = make_listing(db_session, merchant.id, status="online", title="带单房源")
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    # 取消掉在途订单后才能删
    client.post(f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers)

    deleted = client.delete(f"/api/v1/listings/{listing.id}", headers=merchant_headers)
    assert deleted.status_code == 204

    detail = client.get(f"/api/v1/orders/{order['id']}", headers=tenant_headers)
    assert detail.status_code == 200
    assert detail.json()["snapshot"]["title"] == "带单房源"


def test_delete_rejected_when_active_order(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    )

    resp = client.delete(f"/api/v1/listings/{listing.id}", headers=merchant_headers)
    assert resp.status_code == 409
    assert resp.json()["code"] == "LISTING_STATUS_INVALID"


def test_delete_rejected_when_confirmed_order(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)

    resp = client.delete(f"/api/v1/listings/{listing.id}", headers=merchant_headers)
    assert resp.status_code == 409


def test_other_merchant_cannot_delete(
    client, db_session, merchant, other_merchant_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    resp = client.delete(f"/api/v1/listings/{listing.id}", headers=other_merchant_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == "LISTING_NOT_FOUND"


def test_admin_can_delete_any_listing(
    client, db_session, merchant, admin_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    resp = client.delete(f"/api/v1/listings/{listing.id}", headers=admin_headers)
    assert resp.status_code == 204


def test_delete_missing_listing_404(client, merchant_headers) -> None:
    resp = client.delete("/api/v1/listings/999999", headers=merchant_headers)
    assert resp.status_code == 404


# ------------------------------------------------------------------ 管理员下架


def test_admin_offline_listing(client, db_session, merchant, admin_headers) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    resp = client.post(
        f"/api/v1/admin/listings/{listing.id}/offline",
        headers=admin_headers,
        json={"reason": "房源信息与实拍不符"},
    )
    assert resp.status_code == 204, resp.text
    db_session.refresh(listing)
    assert listing.status == "offline"


def test_admin_offline_requires_reason(client, db_session, merchant, admin_headers) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    resp = client.post(
        f"/api/v1/admin/listings/{listing.id}/offline", headers=admin_headers, json={}
    )
    assert resp.status_code == 422


def test_admin_offline_non_online_returns_409(
    client, db_session, merchant, admin_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="draft")
    resp = client.post(
        f"/api/v1/admin/listings/{listing.id}/offline",
        headers=admin_headers,
        json={"reason": "测试"},
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "LISTING_STATUS_INVALID"


def test_admin_listings_include_all_statuses(
    client, db_session, merchant, admin_headers
) -> None:
    make_listing(db_session, merchant.id, status="online", title="管理员看在线")
    make_listing(db_session, merchant.id, status="draft", title="管理员看草稿")

    resp = client.get("/api/v1/admin/listings", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    assert len(items) >= 2
    statuses = {item["status"] for item in items}
    assert "online" in statuses
    assert "draft" in statuses


def test_admin_listings_keyword_filter(client, db_session, merchant, admin_headers) -> None:
    make_listing(db_session, merchant.id, status="online", title="特定关键词房源")
    make_listing(db_session, merchant.id, status="online", title="其它")
    resp = client.get(
        "/api/v1/admin/listings", headers=admin_headers, params={"keyword": "特定关键词"}
    )
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["title"] == "特定关键词房源"


# ------------------------------------------------------------------ 管理员禁用


def test_admin_disable_user_offline_listings(
    client, db_session, merchant, merchant_headers, admin_headers
) -> None:
    online = [
        make_listing(db_session, merchant.id, status="online", title=f"在线{i}")
        for i in range(3)
    ]

    resp = client.post(f"/api/v1/admin/users/{merchant.id}/disable", headers=admin_headers)
    assert resp.status_code == 204, resp.text

    db_session.refresh(merchant)
    assert merchant.status == "disabled"
    for listing in online:
        db_session.refresh(listing)
        assert listing.status == "offline"


def test_disabled_user_token_invalidated(
    client, db_session, merchant, merchant_headers, admin_headers
) -> None:
    assert client.get("/api/v1/auth/me", headers=merchant_headers).status_code == 200
    client.post(f"/api/v1/admin/users/{merchant.id}/disable", headers=admin_headers)
    after = client.get("/api/v1/auth/me", headers=merchant_headers)
    assert after.status_code in (401, 403), after.text


def test_admin_cannot_disable_admin(client, db_session, admin, admin_headers, make_user) -> None:
    other_admin = make_user("admin")
    resp = client.post(f"/api/v1/admin/users/{other_admin.id}/disable", headers=admin_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_FORBIDDEN"

    db_session.refresh(other_admin)
    assert other_admin.status == "active"


def test_enable_user_does_not_restore_listings(
    client, db_session, merchant, admin_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    client.post(f"/api/v1/admin/users/{merchant.id}/disable", headers=admin_headers)
    db_session.refresh(listing)
    assert listing.status == "offline"

    assert (
        client.post(f"/api/v1/admin/users/{merchant.id}/enable", headers=admin_headers).status_code
        == 204
    )
    db_session.refresh(merchant)
    assert merchant.status == "active"
    db_session.refresh(listing)
    assert listing.status == "offline", "启用只恢复账号，不自动上架"


def test_disable_missing_user_404(client, admin_headers) -> None:
    resp = client.post("/api/v1/admin/users/999999/disable", headers=admin_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == "NOT_FOUND"


@pytest.mark.parametrize("path", ["/api/v1/admin/listings", "/api/v1/admin/users/1/disable"])
def test_admin_endpoints_require_admin(client, db_session, merchant_headers, path) -> None:
    method = client.get if path.endswith("listings") else client.post
    resp = method(path, headers=merchant_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_FORBIDDEN"


def test_admin_endpoints_require_login(client) -> None:
    assert client.get("/api/v1/admin/listings").status_code == 401


# ------------------------------------------------------------------ 取消释放房源


def test_cancel_returns_listing_to_online_and_visible(
    client, db_session, merchant, tenant_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="online", title="取消后可见")
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    items = client.get("/api/v1/listings", params={"limit": 50}).json()["items"]
    assert listing.id not in [item["id"] for item in items]

    client.post(f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers)

    db_session.refresh(listing)
    assert listing.status == "online"
    items = client.get("/api/v1/listings", params={"limit": 50}).json()["items"]
    assert listing.id in [item["id"] for item in items]


def test_cancel_paid_order_writes_refund(
    client, db_session, merchant, tenant_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "cancel-refund"},
    )
    resp = client.post(f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers)
    refunds = [p for p in resp.json()["payments"] if p["type"] == "refund"]
    assert len(refunds) == 1
