"""M2 流程用例：跨接口串联，对应 03 的 [FLOW] 条目。"""

from __future__ import annotations

import pytest

from tests.factories import listing_payload, make_listing

pytestmark = [pytest.mark.db, pytest.mark.redis]


def test_draft_edit_three_times_then_detail_matches(
    client, db_session, merchant_headers
) -> None:
    """建草稿 → 改三次 → 详情与最后一次一致。"""
    created = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload(title="初版")
    ).json()

    for title in ("第二版", "第三版", "第四版"):
        resp = client.patch(
            f"/api/v1/listings/{created['id']}",
            headers=merchant_headers,
            json={"title": title},
        )
        assert resp.status_code == 200, resp.text

    detail = client.get(f"/api/v1/listings/{created['id']}", headers=merchant_headers).json()
    assert detail["title"] == "第四版"


def test_publish_visible_then_unpublish_404(client, db_session, merchant_headers) -> None:
    """上架 → 列表能查到 → 下架 → 列表查不到 → 详情 404。"""
    created = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload()
    ).json()

    assert (
        client.patch(
            f"/api/v1/listings/{created['id']}/status",
            headers=merchant_headers,
            json={"status": "online"},
        ).status_code
        == 204
    )

    listed = [
        item["id"]
        for item in client.get("/api/v1/listings", params={"limit": 50}).json()["items"]
    ]
    assert created["id"] in listed

    assert (
        client.patch(
            f"/api/v1/listings/{created['id']}/status",
            headers=merchant_headers,
            json={"status": "offline"},
        ).status_code
        == 204
    )

    listed = [
        item["id"]
        for item in client.get("/api/v1/listings", params={"limit": 50}).json()["items"]
    ]
    assert created["id"] not in listed
    assert client.get(f"/api/v1/listings/{created['id']}").status_code == 404


def test_filters_shrink_across_requests(client, db_session, merchant) -> None:
    """连续加条件，结果集单调收缩，不出现新增。"""
    for index in range(10):
        make_listing(
            db_session,
            merchant.id,
            title=f"收缩{index}",
            region_code="210204" if index % 2 == 0 else "210202",
            rooms=2 if index % 3 else 3,
            rent=200000 + index * 50000,
        )

    previous = None
    for params in (
        {"limit": 50},
        {"limit": 50, "region": "210204"},
        {"limit": 50, "region": "210204", "rooms": "2"},
        {"limit": 50, "region": "210204", "rooms": "2", "rent_max": 400000},
    ):
        ids = {
            item["id"]
            for item in client.get("/api/v1/listings", params=params).json()["items"]
        }
        if previous is not None:
            assert ids <= previous, f"加条件后结果集反而变大：{params}"
        previous = ids


def test_favorite_flow(client, db_session, tenant_headers, published) -> None:
    """收藏 → 列表出现 → 取消 → 列表消失。"""
    assert (
        client.post(f"/api/v1/favorites/{published.id}", headers=tenant_headers).status_code
        == 204
    )
    listed = [
        item["id"]
        for item in client.get("/api/v1/favorites", headers=tenant_headers).json()["items"]
    ]
    assert published.id in listed

    assert (
        client.delete(f"/api/v1/favorites/{published.id}", headers=tenant_headers).status_code
        == 204
    )
    listed = [
        item["id"]
        for item in client.get("/api/v1/favorites", headers=tenant_headers).json()["items"]
    ]
    assert published.id not in listed


def test_list_card_matches_detail(client, db_session, merchant) -> None:
    """从列表点进详情，列表卡字段与详情一致。"""
    make_listing(db_session, merchant.id, title="一致性别", rent=456700, rooms=3, halls=2)

    card = client.get("/api/v1/listings", params={"limit": 50}).json()["items"][0]
    detail = client.get(f"/api/v1/listings/{card['id']}").json()

    for field in ("id", "title", "rent", "area", "cover", "region_name", "layout", "community"):
        assert card[field] == detail[field], field


def test_dictionary_codes_are_usable_for_filtering(client, db_session, merchant) -> None:
    """用字典里的 code 去筛选，结果不为空。"""
    filters = client.get("/api/v1/meta/filters").json()
    region_code = filters["regions"][0]["code"]
    house_type = filters["house_types"][0]["code"]

    make_listing(
        db_session,
        merchant.id,
        region_code=region_code,
        house_type=house_type,
        title="字典可筛",
    )

    resp = client.get(
        "/api/v1/listings",
        params={"region": region_code, "house_type": house_type, "limit": 50},
    )
    assert resp.status_code == 200
    assert resp.json()["items"], "用字典 code 筛不出任何结果"


def test_sort_switch_keeps_order_when_paging(client, db_session, merchant) -> None:
    """切换排序后翻页仍保持同一排序口径。"""
    for index in range(12):
        make_listing(
            db_session, merchant.id, rent=100000 + index * 30000, title=f"排序{index}"
        )

    paged: list[int] = []
    cursor = None
    while True:
        params = {"sort": "price_desc", "limit": 4}
        if cursor:
            params["cursor"] = cursor
        body = client.get("/api/v1/listings", params=params).json()
        paged.extend(item["id"] for item in body["items"])
        cursor = body["next_cursor"]
        if not cursor:
            break

    full = [
        item["id"]
        for item in client.get(
            "/api/v1/listings", params={"sort": "price_desc", "limit": 50}
        ).json()["items"]
    ]
    assert paged == full
