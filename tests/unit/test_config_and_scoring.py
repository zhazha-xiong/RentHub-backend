"""M0/M2 单元测试：配置校验与综合排序分量（本地可跑）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.services.search_service import SortKey


def _settings(**overrides):
    """构造 Settings 时绕开本地 .env，否则真实配置会把“缺失”补齐。"""
    from app.core.config import Settings

    return Settings(_env_file=None, **overrides)


BASE = {
    "DATABASE_URL": "postgresql+psycopg://u:p@localhost/db",
    "REDIS_URL": "redis://localhost:6379/0",
    "JWT_SECRET": "a" * 32,
    "MEDIA_SIGN_SECRET": "b" * 32,
}


def test_composite_weights_sum_must_be_one() -> None:
    """五项权重之和不为 1 时启动即失败，避免排序口径漂移。"""
    ok = _settings(**BASE)
    assert abs(
        ok.COMPOSITE_WEIGHT_FRESH
        + ok.COMPOSITE_WEIGHT_PRICE
        + ok.COMPOSITE_WEIGHT_TRUST
        + ok.COMPOSITE_WEIGHT_TEXT
        + ok.COMPOSITE_WEIGHT_POPULARITY
        - 1.0
    ) < 1e-9

    with pytest.raises(Exception, match="之和必须为 1"):
        _settings(**BASE, COMPOSITE_WEIGHT_FRESH=0.9)


def test_secrets_must_differ() -> None:
    same = "same-secret-value-32-bytes-long"
    with pytest.raises(Exception, match="不能与 JWT_SECRET 相同"):
        _settings(**{**BASE, "JWT_SECRET": same, "MEDIA_SIGN_SECRET": same})


def test_missing_required_lists_variable_name() -> None:
    from app.core.config import missing_required

    partial = dict(BASE)
    partial.pop("MEDIA_SIGN_SECRET")
    with pytest.raises(Exception) as excinfo:
        _settings(**partial)
    assert "MEDIA_SIGN_SECRET" in missing_required(excinfo.value)


def test_cursor_roundtrip() -> None:
    key = SortKey(primary=0.823456, id=42)
    decoded = SortKey.decode(key.encode())
    assert decoded.primary == 0.823456
    assert decoded.id == 42


def test_bad_cursor_raises_validation_error() -> None:
    from app.core.errors import AppError

    with pytest.raises(AppError) as exc:
        SortKey.decode("!!!not-base64!!!")
    assert exc.value.code.value == "VALIDATION_ERROR"


def test_freshness_decays_to_zero_at_thirty_days() -> None:
    from app.services.search_service import _freshness

    now = datetime.now(UTC)
    assert _freshness(now, now) == pytest.approx(1.0)
    assert _freshness(now - timedelta(days=30), now) == pytest.approx(0.0)
    assert _freshness(now - timedelta(days=60), now) == pytest.approx(0.0)
    assert _freshness(None, now) == 0.0


def test_price_fit_handles_equal_prices() -> None:
    from app.services.search_service import _price_fit

    assert _price_fit(300000, 300000, 300000) == 0.5
    assert _price_fit(100, 100, 200) == 1.0
    assert _price_fit(200, 100, 200) == 0.0


def test_merchant_trust_requires_approved_and_active() -> None:
    from app.services.search_service import _merchant_trust

    assert _merchant_trust("active", "approved") == 1.0
    assert _merchant_trust("disabled", "approved") == 0.0
    assert _merchant_trust("active", "pending") == 0.0
    assert _merchant_trust(None, None) == 0.0


def test_completeness_counts_filled_fields() -> None:
    from types import SimpleNamespace

    from app.services.search_service import _completeness

    empty = SimpleNamespace(
        community=None,
        metro_line=None,
        walk_minutes=None,
        floor=None,
        total_floor=None,
        orientation=None,
        decoration=None,
        house_type=None,
        payment_method=None,
        viewing_method=None,
        parking=None,
        description=None,
    )
    assert _completeness(empty) == 0.0

    full = SimpleNamespace(
        community="小区",
        metro_line="1",
        walk_minutes=5,
        floor=3,
        total_floor=18,
        orientation="south",
        decoration="fine",
        house_type="apartment",
        payment_method="monthly",
        viewing_method="onsite",
        parking="有",
        description="这段描述超过三十个字符用来满足完整度计分的要求，确保可以被计入。",
    )
    assert _completeness(full) == 1.0


def test_short_description_does_not_count() -> None:
    from types import SimpleNamespace

    from app.services.search_service import _completeness

    data = dict.fromkeys(
        (
            "community",
            "metro_line",
            "walk_minutes",
            "floor",
            "total_floor",
            "orientation",
            "decoration",
            "house_type",
            "payment_method",
            "viewing_method",
            "parking",
        ),
        None,
    )
    data["description"] = "好房"
    assert _completeness(SimpleNamespace(**data)) == 0.0


def test_area_decimal_keeps_one_place() -> None:
    from app.repositories.listing_repo import area_decimal

    assert area_decimal(88.5) == Decimal("88.5")
    assert area_decimal(88.55) == Decimal("88.5")  # round() 银行家舍入
