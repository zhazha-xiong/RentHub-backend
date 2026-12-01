"""给主要响应模型补 OpenAPI 示例（M7：`/docs` 可直接调通）。

pydantic v2 在类定义时就固化了 schema，事后改 `model_config` 不生效，
因此这里在生成 OpenAPI 之后直接往 `components.schemas` 里注入 `examples`。
示例值都符合真实约束：金额是整数分、时间是 ISO 8601 带时区、枚举取契约里的值。
"""

from __future__ import annotations

from typing import Any

USER_BRIEF: dict[str, Any] = {
    "id": 1,
    "account": "tenant01",
    "role": "tenant",
    "nickname": "静水獭37",
    "phone": "13800138000",
    "status": "active",
    "qualification_status": None,
}

LISTING_CARD: dict[str, Any] = {
    "id": 12,
    "title": "沙河口星海广场两室整租",
    "cover": "/media/listings/2/12-0.jpg",
    "region_name": "沙河口区",
    "community": "星海人家",
    "layout": "2室1厅",
    "area": 88.5,
    "floor_desc": "14/26 层",
    "rent": 320000,
    "tags": ["近地铁", "有电梯", "精装"],
}

ORDER: dict[str, Any] = {
    "id": 3,
    "order_no": "RH20261201-000003",
    "status": "pending",
    "listing_id": 12,
    "snapshot": {"title": "沙河口星海广场两室整租", "rent": 320000},
    "rent": 320000,
    "months": 12,
    "deposit": 320000,
    "service_fee": 16000,
    "total_amount": 4176000,
    "check_in_date": "2026-12-15",
    "created_at": "2026-12-01T10:00:00+08:00",
}

PAYMENT: dict[str, Any] = {
    "id": 5,
    "order_id": 3,
    "type": "pay",
    "amount": 4176000,
    "trade_no": "PAYRH20261201-000003",
    "created_at": "2026-12-01T10:05:00+08:00",
}

EXAMPLES: dict[str, dict[str, Any]] = {
    "RegisterResp": {"id": 1, "account": "tenant01", "role": "tenant", "nickname": "静水獭37"},
    "UserBrief": USER_BRIEF,
    "LoginResp": {
        "access_token": "eyJhbGciOiJIUzI1NiJ9.payload.signature",
        "refresh_token": "eyJhbGciOiJIUzI1NiJ9.payload.signature",
        "expires_in": 1800,
        "user": USER_BRIEF,
    },
    "RefreshResp": {
        "access_token": "eyJhbGciOiJIUzI1NiJ9.payload.signature",
        "refresh_token": "eyJhbGciOiJIUzI1NiJ9.payload.signature",
        "expires_in": 1800,
    },
    "FiltersResp": {
        "regions": [{"code": "210204", "name": "沙河口区"}],
        "metro_lines": [{"code": "1", "name": "地铁1号线"}],
        "house_types": [{"code": "apartment", "name": "普通住宅"}],
        "orientations": [{"code": "south", "name": "南"}],
        "rent_buckets": [{"min": 0, "max": 150000}],
        "facilities": {
            "bed": [{"code": "bed", "name": "床"}],
            "public": [{"code": "wifi", "name": "宽带"}],
        },
    },
    "ListingPage": {"items": [LISTING_CARD], "next_cursor": None},
    "ListingDetail": {
        **LISTING_CARD,
        "description": "南向采光好，家电齐全，拎包入住，步行十分钟到地铁站。",
        "address": "沙河口区中山路 123 号",
        "metro": {"line": "1", "walk_minutes": 8},
        "spec": {
            "rooms": 2,
            "halls": 1,
            "baths": 1,
            "floor": 14,
            "total_floor": 26,
            "orientation": "south",
            "decoration": "fine",
            "house_type": "apartment",
            "rent_type": "whole",
            "available_date": "2026-12-15",
            "min_lease_months": 6,
        },
        "facilities": {"bed": ["床", "空调"], "public": ["宽带", "洗衣机"]},
        "images": ["/media/listings/2/12-0.jpg", "/media/listings/2/12-1.jpg"],
        "price": {"rent": 320000, "deposit": 320000, "service_fee": 16000},
        "merchant": {"id": 2, "name": "商家1", "listing_count": 8, "verified": True},
        "status": "online",
    },
    "OrderPage": {"items": [ORDER], "next_cursor": None},
    "OrderDetail": {
        **ORDER,
        "listing_title": "沙河口星海广场两室整租",
        "cover": "/media/listings/2/12-0.jpg",
        "logs": [
            {
                "from_status": None,
                "to_status": "pending",
                "operator_name": "租客1",
                "reason": None,
                "created_at": "2026-12-01T10:00:00+08:00",
            }
        ],
        "payments": [],
        "can_confirm": False,
        "can_reject": False,
        "can_complete": False,
        "can_cancel": True,
    },
    "PaymentPage": {"items": [PAYMENT], "next_cursor": None},
    "QualificationResp": {
        "id": 1,
        "status": "pending",
        "legal_name": "大连星海房屋中介有限公司",
        "shop_name": "商家1的门店",
        "files": [{"id": 1, "url": "/api/v1/files/qualifications/2/seed-0.jpg"}],
        "submitted_at": "2026-12-01T09:00:00+08:00",
        "reviewed_at": None,
        "reject_reason": None,
        "reviews": [],
    },
    "AdminListingPage": {
        "items": [
            {
                "id": 12,
                "title": "沙河口星海广场两室整租",
                "status": "online",
                "merchant_id": 2,
                "rent": 320000,
                "region_code": "210204",
                "updated_at": "2026-12-01T10:00:00+08:00",
            }
        ],
        "next_cursor": None,
    },
    "AdminQualificationPage": {
        "items": [
            {
                "id": 2,
                "user_id": 3,
                "status": "pending",
                "legal_name": "商家2房屋中介有限公司",
                "shop_name": "商家2的门店",
                "submitted_at": "2026-12-01T09:30:00+08:00",
                "files": [{"id": 3, "url": "/api/v1/files/qualifications/3/seed-0.jpg"}],
            }
        ],
        "next_cursor": None,
    },
    "NotificationPage": {
        "items": [
            {
                "id": 7,
                "type": "order",
                "title": "商家已接单",
                "body": "订单 RH20261201-000003 已确认，房源进入已出租状态。",
                "target_type": "order",
                "target_id": 3,
                "is_read": False,
                "created_at": "2026-12-01T10:10:00+08:00",
            }
        ],
        "next_cursor": None,
        "unread_count": 1,
    },
    "ChatMessagesPage": {
        "items": [
            {
                "id": 1,
                "role": "user",
                "content": "沙河口 两室 3000 以内 有电梯",
                "payload": {},
                "created_at": "2026-12-01T10:00:00+08:00",
            },
            {
                "id": 2,
                "role": "assistant",
                "content": "已记录：沙河口区、2 室、3000 元以内、有电梯。",
                "payload": {"conditions": {"region": "210204", "rooms": 2}},
                "created_at": "2026-12-01T10:00:01+08:00",
            },
        ]
    },
    "PriceResp": {
        "range": {"min": 260000, "max": 340000, "median": 300000},
        "sample_count": 12,
        "relaxed": False,
        "relaxed_on": [],
        "peers": [
            {
                "title": "沙河口星海广场两室整租",
                "area": 88.5,
                "decoration": "fine",
                "rent": 320000,
            }
        ],
        "note": "基于同区域同户型 12 条在架房源统计。",
    },
    "CopyResp": {
        "candidates": [
            {"text": "沙河口精装两室整租", "valid": True, "violations": []},
            {"text": "星海人家两室整租", "valid": False, "violations": ["小区"]},
        ]
    },
    "UploadResp": {
        "object_key": "listings/2/9f3a1c.jpg",
        "url": "/media/listings/2/9f3a1c.jpg",
    },
    "Payment": PAYMENT,
}


def apply_to(spec: dict[str, Any]) -> None:
    """把示例写进 OpenAPI 的 components.schemas。"""
    schemas = spec.get("components", {}).get("schemas", {})
    for name, example in EXAMPLES.items():
        if name in schemas:
            schemas[name]["examples"] = [example]
