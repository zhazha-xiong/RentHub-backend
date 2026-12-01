"""M2 契约：房源 CRUD、上下架、可见性（02 第 3.2 节）。"""

from __future__ import annotations

import pytest

from tests.factories import listing_payload, make_listing

pytestmark = pytest.mark.db


# ------------------------------------------------------------------ 新建与草稿


def test_create_listing_returns_draft(client, db_session, merchant, merchant_headers) -> None:
    resp = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload()
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "draft"
    assert body["id"] > 0
    assert body["price"]["rent"] == 300000


@pytest.mark.parametrize(
    "drop",
    ["title", "region_code", "rent", "rent_type", "available_date", "area", "address", "rooms"],
)
def test_create_listing_requires_fields(client, db_session, merchant_headers, drop) -> None:
    payload = listing_payload()
    payload.pop(drop, None)
    resp = client.post("/api/v1/listings", headers=merchant_headers, json=payload)
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "VALIDATION_ERROR"
    assert drop in resp.json()["details"]["fields"]


def test_create_listing_rejects_unknown_region(client, db_session, merchant_headers) -> None:
    payload = listing_payload(region_code="999999")
    resp = client.post("/api/v1/listings", headers=merchant_headers, json=payload)
    assert resp.status_code == 422


def test_draft_not_visible_in_public_list(client, db_session, merchant_headers) -> None:
    created = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload()
    ).json()
    resp = client.get("/api/v1/listings")
    assert resp.status_code == 200
    assert created["id"] not in [item["id"] for item in resp.json()["items"]]


def test_only_owner_can_update(
    client, db_session, merchant_headers, other_merchant_headers
) -> None:
    created = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload()
    ).json()
    resp = client.put(
        f"/api/v1/listings/{created['id']}",
        headers=other_merchant_headers,
        json=listing_payload(title="改别人的房"),
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == "LISTING_NOT_FOUND"


def test_tenant_cannot_create_listing(client, db_session, tenant_headers) -> None:
    resp = client.post("/api/v1/listings", headers=tenant_headers, json=listing_payload())
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_FORBIDDEN"


# ------------------------------------------------------------------ 上架下架


def test_publish_requires_image(client, db_session, merchant_headers) -> None:
    created = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload(images=[])
    ).json()
    resp = client.patch(
        f"/api/v1/listings/{created['id']}/status",
        headers=merchant_headers,
        json={"status": "online"},
    )
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"


def test_publish_sets_online_and_published_at(
    client, db_session, merchant_headers, published
) -> None:
    detail = client.get(f"/api/v1/listings/{published.id}").json()
    assert detail["status"] == "online"

    from app.repositories import listing_repo

    row = listing_repo.get(db_session, published.id)
    assert row.published_at is not None


def test_unpublish_removes_from_list(client, db_session, merchant_headers, published) -> None:
    assert published.id in [item["id"] for item in client.get("/api/v1/listings").json()["items"]]
    resp = client.patch(
        f"/api/v1/listings/{published.id}/status",
        headers=merchant_headers,
        json={"status": "offline"},
    )
    assert resp.status_code == 204
    assert published.id not in [
        item["id"] for item in client.get("/api/v1/listings").json()["items"]
    ]
    assert client.get(f"/api/v1/listings/{published.id}").status_code == 404


def test_cannot_publish_twice(client, db_session, merchant_headers, published) -> None:
    resp = client.patch(
        f"/api/v1/listings/{published.id}/status",
        headers=merchant_headers,
        json={"status": "online"},
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "LISTING_STATUS_INVALID"


# ------------------------------------------------------------------ locked / rented 只读


def test_locked_listing_rejects_rent_change(
    client, db_session, merchant_headers, locked_listing
) -> None:
    payload = listing_payload(rent=999900)
    resp = client.put(
        f"/api/v1/listings/{locked_listing.id}", headers=merchant_headers, json=payload
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "LISTING_STATUS_INVALID"


def test_locked_listing_allows_description_change(
    client, db_session, merchant_headers, locked_listing
) -> None:
    """locked 房源只能改图片与描述，走 PATCH 局部更新。"""
    resp = client.patch(
        f"/api/v1/listings/{locked_listing.id}",
        headers=merchant_headers,
        json={"description": "补充了房屋描述，字数目的大于三十个字符以满足完整度计分口径要求"},
    )
    assert resp.status_code == 200, resp.text
    assert "补充了房屋描述" in resp.json()["description"]


def test_locked_listing_rejects_other_fields_via_patch(
    client, db_session, merchant_headers, locked_listing
) -> None:
    """状态判定先于字段校验：夹带租金直接被状态拒绝。"""
    resp = client.patch(
        f"/api/v1/listings/{locked_listing.id}",
        headers=merchant_headers,
        json={"description": "只改描述", "rent": 1},
    )
    assert resp.status_code == 409
    body = resp.json()
    assert body["code"] == "LISTING_STATUS_INVALID"
    assert "rent" in body["details"]["fields"]


def test_patch_online_listing_only_allows_description_and_images(
    client, db_session, merchant_headers, published
) -> None:
    ok = client.patch(
        f"/api/v1/listings/{published.id}",
        headers=merchant_headers,
        json={"description": "上架之后补充一段更完整的描述，方便租客了解房屋情况与周边配套"},
    )
    assert ok.status_code == 200, ok.text

    blocked = client.patch(
        f"/api/v1/listings/{published.id}",
        headers=merchant_headers,
        json={"rent": 999999},
    )
    assert blocked.status_code == 409
    assert "rent" in blocked.json()["details"]["fields"]


def test_locked_listing_cannot_toggle_status(
    client, db_session, merchant_headers, locked_listing
) -> None:
    resp = client.patch(
        f"/api/v1/listings/{locked_listing.id}/status",
        headers=merchant_headers,
        json={"status": "offline"},
    )
    assert resp.status_code == 409


# ------------------------------------------------------------------ 可见性


def test_public_list_only_online(client, db_session, merchant_headers, all_status_listings) -> None:
    items = client.get("/api/v1/listings", params={"limit": 50}).json()["items"]
    ids = {item["id"] for item in items}
    for status, listing in all_status_listings.items():
        if status == "online":
            assert listing.id in ids, f"{status} 应可见"
        else:
            assert listing.id not in ids, f"{status} 不应出现在公开列表"


def test_offline_detail_404_for_others_but_200_for_owner(
    client, db_session, merchant_headers, published
) -> None:
    client.patch(
        f"/api/v1/listings/{published.id}/status",
        headers=merchant_headers,
        json={"status": "offline"},
    )
    assert client.get(f"/api/v1/listings/{published.id}").status_code == 404
    owner_view = client.get(f"/api/v1/listings/{published.id}", headers=merchant_headers)
    assert owner_view.status_code == 200


def test_detail_of_missing_listing_404(client) -> None:
    resp = client.get("/api/v1/listings/99999999")
    assert resp.status_code == 404
    assert resp.json()["code"] == "LISTING_NOT_FOUND"


# ------------------------------------------------------------------ 详情字段


def test_detail_fields_complete(client, db_session, merchant_headers, published) -> None:
    detail = client.get(f"/api/v1/listings/{published.id}").json()
    assert set(detail) >= {
        "id",
        "title",
        "cover",
        "region_name",
        "layout",
        "area",
        "rent",
        "description",
        "address",
        "metro",
        "spec",
        "facilities",
        "images",
        "price",
        "merchant",
        "status",
        "tags",
    }
    assert detail["layout"] == "2室1厅"
    assert detail["region_name"] == "沙河口区"
    assert detail["spec"]["rent_type"] == "whole"
    assert detail["merchant"]["id"] == published.merchant_id
    assert detail["merchant"]["listing_count"] >= 1


def test_detail_service_fee_is_rent_times_rate(
    client, db_session, merchant_headers, published
) -> None:
    """详情页展示的单月服务费 = rent × 费率。"""
    detail = client.get(f"/api/v1/listings/{published.id}").json()
    expected = round(published.rent * float(published.service_fee_rate))
    assert detail["price"]["service_fee"] == expected


def test_soft_deleted_listing_hidden_from_list_and_detail(
    client, db_session, merchant_headers, merchant
) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    from datetime import UTC, datetime

    listing.deleted_at = datetime.now(UTC)
    db_session.flush()

    items = client.get("/api/v1/listings", params={"limit": 50}).json()["items"]
    assert listing.id not in [item["id"] for item in items]
    assert client.get(f"/api/v1/listings/{listing.id}").status_code == 404
    assert (
        client.get(f"/api/v1/listings/{listing.id}", headers=merchant_headers).status_code
        == 404
    )
