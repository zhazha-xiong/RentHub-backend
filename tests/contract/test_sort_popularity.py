"""契约变更：综合排序第 5 分量 popularity 与权重口径。"""

from __future__ import annotations

import pytest

from tests.factories import make_listing

pytestmark = [pytest.mark.db, pytest.mark.redis]


def _weights():
    from app.core.config import settings

    return {
        "fresh": settings.COMPOSITE_WEIGHT_FRESH,
        "price": settings.COMPOSITE_WEIGHT_PRICE,
        "trust": settings.COMPOSITE_WEIGHT_TRUST,
        "text": settings.COMPOSITE_WEIGHT_TEXT,
        "popularity": settings.COMPOSITE_WEIGHT_POPULARITY,
    }


def test_default_weights_sum_to_one() -> None:
    weights = _weights()
    assert abs(sum(weights.values()) - 1.0) < 1e-9
    assert weights == {
        "fresh": 0.50,
        "price": 0.26,
        "trust": 0.12,
        "text": 0.07,
        "popularity": 0.05,
    }


def test_five_weight_config_rejects_bad_sum() -> None:
    from app.core.config import Settings

    base = {
        "_env_file": None,
        "DATABASE_URL": "postgresql+psycopg://u:p@localhost/db",
        "REDIS_URL": "redis://localhost:6379/0",
        "JWT_SECRET": "a" * 32,
        "MEDIA_SIGN_SECRET": "b" * 32,
    }
    # 旧的四项权重直接拿来当五项用，和不足 1
    with pytest.raises(Exception, match="五项之和必须为 1"):
        Settings(**base, COMPOSITE_WEIGHT_POPULARITY=0.0)


def test_popularity_normalisation() -> None:
    from types import SimpleNamespace

    from app.services.search_service import _popularity

    assert _popularity(SimpleNamespace(favorite_count=0), 50) == 0.0
    assert _popularity(SimpleNamespace(favorite_count=25), 50) == 0.5
    assert _popularity(SimpleNamespace(favorite_count=50), 50) == 1.0
    # 封顶后不再增长
    assert _popularity(SimpleNamespace(favorite_count=500), 50) == 1.0
    assert _popularity(SimpleNamespace(favorite_count=None), 50) == 0.0


def test_popular_listing_ranks_higher(client, db_session, merchant, monkeypatch) -> None:
    """其余条件相同时，收藏多的房源排在前面。"""
    from app.core.config import settings

    # 只留收藏热度分量，隔离其它干扰
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_FRESH", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_PRICE", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_TRUST", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_TEXT", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_POPULARITY", 1.0, raising=False)

    cold = make_listing(db_session, merchant.id, title="没人收藏", favorite_count=0)
    warm = make_listing(db_session, merchant.id, title="很多人收藏", favorite_count=40)

    items = client.get(
        "/api/v1/listings", params={"sort": "composite", "limit": 50}
    ).json()["items"]
    order = [item["id"] for item in items]
    assert order.index(warm.id) < order.index(cold.id)


def test_favorite_repeat_is_idempotent_and_count_once(
    client, db_session, merchant, tenant_headers
) -> None:
    """同一租客重复收藏只加一次，收藏热度按去重后的计。"""
    listing = make_listing(db_session, merchant.id, title="重复收藏", favorite_count=0)

    for _ in range(3):
        assert (
            client.post(f"/api/v1/favorites/{listing.id}", headers=tenant_headers).status_code
            == 204
        )

    db_session.refresh(listing)
    assert listing.favorite_count == 1


def test_popularity_reflects_multiple_users(
    client, db_session, merchant, make_user, redis_ready
) -> None:
    """多个租客各收藏一次，计数累加，热度分量随之上升。"""
    from types import SimpleNamespace

    from app.services.search_service import _popularity

    listing = make_listing(db_session, merchant.id, title="多人收藏", favorite_count=0)
    headers_list = []
    for index in range(3):
        user = make_user("tenant", account=f"popu{index:04d}")
        resp = client.post(
            "/api/v1/auth/login",
            json={"account": user.account, "password": "Passw0rd123", "role": "tenant"},
        )
        headers_list.append({"Authorization": f"Bearer {resp.json()['access_token']}"})

    for headers in headers_list:
        assert client.post(f"/api/v1/favorites/{listing.id}", headers=headers).status_code == 204

    db_session.refresh(listing)
    assert listing.favorite_count == 3
    assert _popularity(listing) == pytest.approx(0.06)
    assert _popularity(SimpleNamespace(favorite_count=0)) == 0.0
    assert _popularity(listing) > _popularity(SimpleNamespace(favorite_count=0))
