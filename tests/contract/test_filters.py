"""M2 契约：筛选、排序、游标分页、字典与收藏（02 第 3.2、3.3 节）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from tests.factories import make_listing

pytestmark = pytest.mark.db


def _ids(resp) -> list[int]:
    assert resp.status_code == 200, resp.text
    return [item["id"] for item in resp.json()["items"]]


# ------------------------------------------------------------------ 字典


def test_filters_anonymous_returns_six_groups(client) -> None:
    resp = client.get("/api/v1/meta/filters")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {
        "regions",
        "metro_lines",
        "house_types",
        "orientations",
        "rent_buckets",
        "facilities",
    }
    for key in ("regions", "metro_lines", "house_types", "orientations"):
        assert body[key], f"{key} 不能为空"
    assert body["rent_buckets"]


def test_filters_regions_exactly_thirteen(client) -> None:
    body = client.get("/api/v1/meta/filters").json()
    assert len(body["regions"]) == 13
    codes = [item["code"] for item in body["regions"]]
    assert len(set(codes)) == 13
    assert "210204" in codes  # 沙河口区


def test_filters_facilities_eight_and_eight(client) -> None:
    body = client.get("/api/v1/meta/filters").json()
    assert len(body["facilities"]["bed"]) == 8
    assert len(body["facilities"]["public"]) == 8


def test_filters_rent_buckets_shape(client) -> None:
    buckets = client.get("/api/v1/meta/filters").json()["rent_buckets"]
    assert buckets[0]["min"] == 0
    assert buckets[-1]["max"] is None
    assert all(bucket["min"] < (bucket["max"] or 10**12) for bucket in buckets)


# ------------------------------------------------------------------ 筛选


def test_filter_by_region(client, db_session, merchant) -> None:
    target = make_listing(db_session, merchant.id, region_code="210204")
    other = make_listing(db_session, merchant.id, region_code="210202", title="别处")
    ids = _ids(client.get("/api/v1/listings", params={"region": "210204", "limit": 50}))
    assert target.id in ids
    assert other.id not in ids


def test_region_wins_over_metro_line(client, db_session, merchant) -> None:
    """同时传 region 与 metro_line，以 region 为准。"""
    both = make_listing(
        db_session, merchant.id, region_code="210202", metro_line="2", title="西岗二号"
    )
    ids = _ids(
        client.get(
            "/api/v1/listings",
            params={"region": "210204", "metro_line": "2", "limit": 50},
        )
    )
    assert both.id not in ids


def test_filter_rent_range_and_rooms(client, db_session, merchant) -> None:
    hit = make_listing(db_session, merchant.id, rent=280000, rooms=2, title="命中")
    make_listing(db_session, merchant.id, rent=900000, rooms=2, title="太贵")
    make_listing(db_session, merchant.id, rent=280000, rooms=4, title="室数不符")

    ids = _ids(
        client.get(
            "/api/v1/listings",
            params={"rent_min": 250000, "rent_max": 300000, "rooms": "2", "limit": 50},
        )
    )
    assert hit.id in ids
    assert len(ids) == 1


def test_filter_rooms_five_means_five_plus(client, db_session, merchant) -> None:
    five = make_listing(db_session, merchant.id, rooms=5, title="五室")
    six = make_listing(db_session, merchant.id, rooms=6, title="六室")
    two = make_listing(db_session, merchant.id, rooms=2, title="两室")
    ids = _ids(client.get("/api/v1/listings", params={"rooms": "5", "limit": 50}))
    assert five.id in ids and six.id in ids
    assert two.id not in ids


def test_filter_near_metro(client, db_session, merchant) -> None:
    near = make_listing(db_session, merchant.id, metro_line="1", walk_minutes=10, title="近")
    far = make_listing(db_session, merchant.id, metro_line="1", walk_minutes=60, title="远")
    ids = _ids(client.get("/api/v1/listings", params={"near_metro": "true", "limit": 50}))
    assert near.id in ids
    assert far.id not in ids


def test_filter_elevator_and_rent_type(client, db_session, merchant) -> None:
    hit = make_listing(
        db_session, merchant.id, has_elevator=True, rent_type="shared", title="有梯合租"
    )
    make_listing(db_session, merchant.id, has_elevator=False, rent_type="shared", title="无梯")
    ids = _ids(
        client.get(
            "/api/v1/listings",
            params={"has_elevator": "true", "rent_type": "shared", "limit": 50},
        )
    )
    assert hit.id in ids and len(ids) == 1


def test_filters_shrink_monotonically(client, db_session, merchant) -> None:
    """连续加条件，结果集只减不增。"""
    for index in range(6):
        make_listing(
            db_session,
            merchant.id,
            title=f"房源{index}",
            region_code="210204" if index % 2 == 0 else "210202",
            rent=200000 + index * 100000,
            rooms=2 if index % 2 == 0 else 3,
        )
    base = _ids(client.get("/api/v1/listings", params={"limit": 50}))
    step1 = _ids(client.get("/api/v1/listings", params={"region": "210204", "limit": 50}))
    step2 = _ids(
        client.get(
            "/api/v1/listings",
            params={"region": "210204", "rooms": "2", "limit": 50},
        )
    )
    step3 = _ids(
        client.get(
            "/api/v1/listings",
            params={"region": "210204", "rooms": "2", "rent_max": 250000, "limit": 50},
        )
    )
    assert set(step1) <= set(base)
    assert set(step2) <= set(step1)
    assert set(step3) <= set(step2)


# ------------------------------------------------------------------ 排序


def test_price_asc_and_desc_are_reverse(client, db_session, merchant) -> None:
    for index, rent in enumerate([100000, 300000, 500000, 700000]):
        make_listing(db_session, merchant.id, rent=rent, title=f"房{index}")

    asc = client.get(
        "/api/v1/listings", params={"sort": "price_asc", "limit": 50}
    ).json()["items"]
    desc = client.get(
        "/api/v1/listings", params={"sort": "price_desc", "limit": 50}
    ).json()["items"]
    assert [item["id"] for item in asc] == [item["id"] for item in desc][::-1]
    assert [item["rent"] for item in asc] == sorted(item["rent"] for item in asc)


def test_latest_orders_by_published_at_desc(client, db_session, merchant) -> None:
    base = datetime.now(UTC)
    old = make_listing(db_session, merchant.id, title="旧")
    new = make_listing(db_session, merchant.id, title="新")
    old.published_at = base - timedelta(days=10)
    new.published_at = base
    db_session.flush()

    items = client.get(
        "/api/v1/listings", params={"sort": "latest", "limit": 50}
    ).json()["items"]
    order = [item["id"] for item in items]
    assert order.index(new.id) < order.index(old.id)


def test_composite_weight_change_alters_order(client, db_session, merchant, monkeypatch) -> None:
    """调整权重配置后综合排序结果应变化，且高分项靠前。"""
    from app.core.config import settings

    fresh = make_listing(db_session, merchant.id, rent=900000, title="新且贵")
    cheap = make_listing(db_session, merchant.id, rent=100000, title="旧且便宜")
    fresh.published_at = datetime.now(UTC)
    cheap.published_at = datetime.now(UTC) - timedelta(days=29)
    db_session.flush()

    # 价格权重拉满时，便宜的靠前
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_FRESH", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_PRICE", 1.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_TRUST", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_TEXT", 0.0, raising=False)
    by_price = [
        item["id"]
        for item in client.get(
            "/api/v1/listings", params={"sort": "composite", "limit": 50}
        ).json()["items"]
    ]
    assert by_price.index(cheap.id) < by_price.index(fresh.id)

    # 新鲜度权重拉满时，新的靠前
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_FRESH", 1.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_PRICE", 0.0, raising=False)
    by_fresh = [
        item["id"]
        for item in client.get(
            "/api/v1/listings", params={"sort": "composite", "limit": 50}
        ).json()["items"]
    ]
    assert by_fresh.index(fresh.id) < by_fresh.index(cheap.id)


def test_composite_equal_prices_use_half_score(client, db_session, merchant) -> None:
    """结果集价格全相同时 price_fit 取 0.5，不出现除零。"""
    for index in range(3):
        make_listing(db_session, merchant.id, rent=300000, title=f"同价{index}")
    resp = client.get("/api/v1/listings", params={"sort": "composite", "limit": 50})
    assert resp.status_code == 200
    assert len(resp.json()["items"]) >= 3


# ------------------------------------------------------------------ 分页


def test_default_limit_is_twenty(client, db_session, merchant) -> None:
    for index in range(25):
        make_listing(db_session, merchant.id, title=f"分页{index}")
    body = client.get("/api/v1/listings").json()
    assert len(body["items"]) <= 20


def test_limit_over_fifty_clamped_to_fifty(client, db_session, merchant) -> None:
    """03 的用例：传 limit=100 按 50 处理，而不是报错。"""
    for index in range(55):
        make_listing(db_session, merchant.id, title=f"夹{index}")
    resp = client.get("/api/v1/listings", params={"limit": 100})
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["items"]) == 50


@pytest.mark.parametrize("sort", ["composite", "latest", "price_asc", "price_desc"])
def test_cursor_pagination_no_duplicates_no_gaps(client, db_session, merchant, sort) -> None:
    """按游标翻到底：id 无重复、总数等于库内符合条件总数。"""
    expected: set[int] = set()
    for index in range(23):
        listing = make_listing(
            db_session,
            merchant.id,
            rent=100000 + index * 1000,
            title=f"游标{index}",
        )
        expected.add(listing.id)

    seen: list[int] = []
    cursor = None
    for _ in range(20):
        params = {"sort": sort, "limit": 5}
        if cursor:
            params["cursor"] = cursor
        body = client.get("/api/v1/listings", params=params).json()
        seen.extend(item["id"] for item in body["items"])
        cursor = body["next_cursor"]
        if not cursor:
            break

    assert len(seen) == len(set(seen)), "翻页出现重复"
    assert set(seen) == expected, "翻页有遗漏或多了别的房源"


def test_pagination_keeps_sort_order(client, db_session, merchant) -> None:
    for index in range(12):
        make_listing(db_session, merchant.id, rent=100000 + index * 10000, title=f"序{index}")

    collected: list[int] = []
    cursor = None
    while True:
        params = {"sort": "price_asc", "limit": 5}
        if cursor:
            params["cursor"] = cursor
        body = client.get("/api/v1/listings", params=params).json()
        collected.extend(item["id"] for item in body["items"])
        cursor = body["next_cursor"]
        if not cursor:
            break

    rows = client.get(
        "/api/v1/listings", params={"sort": "price_asc", "limit": 50}
    ).json()["items"]
    one_shot = [item["id"] for item in rows]
    assert collected == one_shot


def test_bad_cursor_returns_422(client) -> None:
    resp = client.get("/api/v1/listings", params={"cursor": "not-a-cursor"})
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"


# ------------------------------------------------------------------ 收藏


def test_favorite_is_idempotent(client, db_session, tenant_headers, published) -> None:
    first = client.post(f"/api/v1/favorites/{published.id}", headers=tenant_headers)
    second = client.post(f"/api/v1/favorites/{published.id}", headers=tenant_headers)
    assert first.status_code == 204
    assert second.status_code == 204

    items = client.get("/api/v1/favorites", headers=tenant_headers).json()["items"]
    assert [item["id"] for item in items].count(published.id) == 1


def test_unfavorite_missing_is_204(client, tenant_headers) -> None:
    resp = client.delete("/api/v1/favorites/999999", headers=tenant_headers)
    assert resp.status_code == 204


def test_favorite_then_remove(client, db_session, tenant_headers, published) -> None:
    client.post(f"/api/v1/favorites/{published.id}", headers=tenant_headers)
    assert published.id in [
        item["id"]
        for item in client.get("/api/v1/favorites", headers=tenant_headers).json()["items"]
    ]
    client.delete(f"/api/v1/favorites/{published.id}", headers=tenant_headers)
    assert published.id not in [
        item["id"]
        for item in client.get("/api/v1/favorites", headers=tenant_headers).json()["items"]
    ]


def test_favorites_ordered_by_time_desc(client, db_session, tenant_headers, merchant) -> None:
    first = make_listing(db_session, merchant.id, title="先收")
    second = make_listing(db_session, merchant.id, title="后收")
    client.post(f"/api/v1/favorites/{first.id}", headers=tenant_headers)
    client.post(f"/api/v1/favorites/{second.id}", headers=tenant_headers)
    items = client.get("/api/v1/favorites", headers=tenant_headers).json()["items"]
    ids = [item["id"] for item in items]
    assert ids.index(second.id) < ids.index(first.id)


def test_favorite_requires_login(client, published) -> None:
    assert client.post(f"/api/v1/favorites/{published.id}").status_code == 401


def test_favorite_nonexistent_listing_404(client, tenant_headers) -> None:
    resp = client.post("/api/v1/favorites/999999", headers=tenant_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == "LISTING_NOT_FOUND"


def test_area_is_float_in_card(client, db_session, merchant) -> None:
    make_listing(db_session, merchant.id, area=Decimal("88.5"))
    item = client.get("/api/v1/listings", params={"limit": 50}).json()["items"][0]
    assert isinstance(item["area"], float)
    assert item["area"] == 88.5
