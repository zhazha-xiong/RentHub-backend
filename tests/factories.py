"""造数据工厂：房源与图片。

所有字段都对齐 02 第 2.2.5 节，默认值可以直接上架，个别用例按需覆写。
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.models.listing import Listing, ListingImage
from sqlalchemy.orm import Session


def listing_payload(**overrides: Any) -> dict[str, Any]:
    """POST /listings 的合法请求体。"""
    payload: dict[str, Any] = {
        "title": "沙河口星海广场两室整租",
        "description": "南向采光好，家电齐全，拎包入住，步行十分钟到地铁站。",
        "region_code": "210204",
        "community": "星海人家",
        "address": "沙河口区中山路 123 号",
        "metro_line": "1",
        "walk_minutes": 8,
        "rooms": 2,
        "halls": 1,
        "baths": 1,
        "area": 88.5,
        "floor": 14,
        "total_floor": 26,
        "orientation": "south",
        "decoration": "fine",
        "house_type": "apartment",
        "rent_type": "whole",
        "has_elevator": True,
        "facilities": {"bed": ["bed", "air_conditioner"], "public": ["wifi", "washer"]},
        "rent": 300000,
        "deposit": 300000,
        "available_date": (date.today() + timedelta(days=7)).isoformat(),
        "min_lease_months": 6,
        "payment_method": "monthly",
        "viewing_method": "appointment",
        "parking": "地面车位",
        "images": ["listings/1/cover.jpg"],
    }
    payload.update(overrides)
    return payload


def make_listing(
    db: Session,
    merchant_id: int,
    *,
    status: str = "online",
    images: int = 1,
    **overrides: Any,
) -> Listing:
    """直接落库的房源，默认 online 且带 1 张图。"""
    data: dict[str, Any] = {
        "title": overrides.pop("title", "测试房源"),
        "description": overrides.pop(
            "description", "房源描述足够长以满足完整度计分口径，需要三十个字符以上的内容。"
        ),
        "region_code": overrides.pop("region_code", "210204"),
        "community": overrides.pop("community", "测试小区"),
        "address": overrides.pop("address", "测试地址 1 号"),
        "metro_line": overrides.pop("metro_line", "1"),
        "walk_minutes": overrides.pop("walk_minutes", 8),
        "rooms": overrides.pop("rooms", 2),
        "halls": overrides.pop("halls", 1),
        "baths": overrides.pop("baths", 1),
        "area": overrides.pop("area", Decimal("88.5")),
        "floor": overrides.pop("floor", 14),
        "total_floor": overrides.pop("total_floor", 26),
        "orientation": overrides.pop("orientation", "south"),
        "decoration": overrides.pop("decoration", "fine"),
        "house_type": overrides.pop("house_type", "apartment"),
        "rent_type": overrides.pop("rent_type", "whole"),
        "has_elevator": overrides.pop("has_elevator", True),
        "facilities": overrides.pop("facilities", {"bed": ["bed"], "public": ["wifi"]}),
        "rent": overrides.pop("rent", 300000),
        "deposit": overrides.pop("deposit", 300000),
        "service_fee_rate": overrides.pop("service_fee_rate", Decimal("0.050")),
        "available_date": overrides.pop("available_date", date.today() + timedelta(days=7)),
        "min_lease_months": overrides.pop("min_lease_months", 6),
        "payment_method": overrides.pop("payment_method", "monthly"),
        "viewing_method": overrides.pop("viewing_method", "appointment"),
        "parking": overrides.pop("parking", "地面车位"),
        "status": status,
    }
    data.update(overrides)
    if status in ("online", "locked", "rented"):
        from datetime import UTC, datetime

        data.setdefault("published_at", datetime.now(UTC))

    listing = Listing(merchant_id=merchant_id, **data)
    db.add(listing)
    db.flush()

    for index in range(images):
        db.add(
            ListingImage(
                listing_id=listing.id,
                object_key=f"listings/{merchant_id}/{listing.id}-{index}.jpg",
                sort=index,
                is_cover=index == 0,
            )
        )
    db.flush()
    return listing
