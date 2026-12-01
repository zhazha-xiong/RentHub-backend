"""M2 补充契约：PATCH 局部更新语义与综合排序分量取值。"""

from __future__ import annotations

import pytest

from tests.factories import listing_payload, make_listing

pytestmark = pytest.mark.db


def test_patch_draft_only_updates_given_field(client, db_session, merchant_headers) -> None:
    """PATCH 只传 rent，其余字段保持原值。"""
    created = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload(title="保持原值")
    ).json()

    resp = client.patch(
        f"/api/v1/listings/{created['id']}",
        headers=merchant_headers,
        json={"rent": 123456},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["price"]["rent"] == 123456
    assert body["title"] == "保持原值"
    assert body["region_name"] == "沙河口区"
    assert body["spec"]["rooms"] == 2


def test_patch_draft_keeps_area_and_address(client, db_session, merchant_headers) -> None:
    created = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload(area=77.5)
    ).json()
    client.patch(
        f"/api/v1/listings/{created['id']}",
        headers=merchant_headers,
        json={"title": "只改标题"},
    )
    detail = client.get(f"/api/v1/listings/{created['id']}", headers=merchant_headers).json()
    assert detail["area"] == 77.5
    assert detail["address"] == "沙河口区中山路 123 号"


def test_composite_price_fit_extremes(client, db_session, merchant, monkeypatch) -> None:
    """同一结果集内价格最低的房源 price_fit 为 1，最高为 0。"""
    from app.core.config import settings
    from app.services import search_service

    cheapest = make_listing(db_session, merchant.id, rent=100000, title="最便宜")
    middle = make_listing(db_session, merchant.id, rent=300000, title="中间")
    priciest = make_listing(db_session, merchant.id, rent=900000, title="最贵")

    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_FRESH", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_PRICE", 1.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_TRUST", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_TEXT", 0.0, raising=False)

    rows = [cheapest, middle, priciest]
    scores = search_service.composite_scores(rows, {}, {})
    assert scores[cheapest.id] == pytest.approx(1.0)
    assert scores[priciest.id] == pytest.approx(0.0)
    assert 0.0 < scores[middle.id] < 1.0

    # 接口层：便宜的排在前面
    items = client.get(
        "/api/v1/listings", params={"sort": "composite", "limit": 50}
    ).json()["items"]
    order = [item["id"] for item in items]
    assert order.index(cheapest.id) < order.index(priciest.id)
