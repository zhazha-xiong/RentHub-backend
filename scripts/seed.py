"""种子数据：三种角色各 2 个账号、8 套在架房源、2 条待审资质、若干订单。

用法：
    python scripts/seed.py            # 灌种子数据（幂等，重复执行不重复插入）
    python scripts/seed.py --reset    # 先清空业务数据再灌

账号统一密码 `Passw0rd123`：
    租客 tenant01 / tenant02
    商家 merchant01 / merchant02
    管理员 admin01 / admin02

商家的资质状态：merchant01 已通过，merchant02 待审核。
"""

from __future__ import annotations

import argparse
import base64
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import storage
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models.ai import AiMessage, AiSession, PriceStat
from app.models.listing import Favorite, Listing, ListingImage
from app.models.notification import Notification
from app.models.order import Order, OrderStatusLog, Payment
from app.models.qualification import (
    MerchantQualification,
    QualificationFile,
    QualificationReview,
)
from app.models.user import User
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

PASSWORD = "Passw0rd123"

# 1x1 有效 JPEG 占位图，确保种子图片在 MEDIA_ROOT 下物理存在，避免 /media 与 /files 返回 404
_SEED_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////"
    "////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFAAB"
    "AAAAAAAAAAAAAAAAAAAACf/aAAgBAQABPxA="
)


def _ensure_media_file(object_key: str) -> None:
    if not storage.exists(object_key):
        storage.put(object_key, _SEED_JPEG)

TENANTS = ["tenant01", "tenant02"]
MERCHANTS = ["merchant01", "merchant02"]
ADMINS = ["admin01", "admin02"]

LISTINGS = [
    {
        "title": "沙河口星海广场两室整租",
        "region_code": "210204",
        "community": "星海人家",
        "address": "沙河口区中山路 123 号",
        "metro_line": "1",
        "walk_minutes": 8,
        "rooms": 2,
        "halls": 1,
        "baths": 1,
        "area": Decimal("88.5"),
        "floor": 14,
        "total_floor": 26,
        "orientation": "south",
        "decoration": "fine",
        "house_type": "apartment",
        "rent_type": "whole",
        "has_elevator": True,
        "rent": 320000,
        "deposit": 320000,
    },
    {
        "title": "高新园区万达旁一室精装",
        "region_code": "210284",
        "community": "万达广场公寓",
        "address": "高新园区软件园东路 8 号",
        "metro_line": "1",
        "walk_minutes": 5,
        "rooms": 1,
        "halls": 1,
        "baths": 1,
        "area": Decimal("46.0"),
        "floor": 9,
        "total_floor": 22,
        "orientation": "east",
        "decoration": "fine",
        "house_type": "loft",
        "rent_type": "whole",
        "has_elevator": True,
        "rent": 210000,
        "deposit": 210000,
    },
    {
        "title": "中山区青泥洼桥三室合租主卧",
        "region_code": "210202",
        "community": "人民路小区",
        "address": "中山区人民路 45 号",
        "metro_line": "2",
        "walk_minutes": 12,
        "rooms": 3,
        "halls": 1,
        "baths": 2,
        "area": Decimal("105.0"),
        "floor": 6,
        "total_floor": 18,
        "orientation": "southwest",
        "decoration": "simple",
        "house_type": "old",
        "rent_type": "shared",
        "has_elevator": False,
        "rent": 135000,
        "deposit": 135000,
    },
    {
        "title": "甘井子华南广场两室整租",
        "region_code": "210211",
        "community": "华南新城",
        "address": "甘井子区华南路 66 号",
        "metro_line": "5",
        "walk_minutes": 10,
        "rooms": 2,
        "halls": 1,
        "baths": 1,
        "area": Decimal("76.0"),
        "floor": 11,
        "total_floor": 30,
        "orientation": "north_south",
        "decoration": "simple",
        "house_type": "apartment",
        "rent_type": "whole",
        "has_elevator": True,
        "rent": 240000,
        "deposit": 240000,
    },
    {
        "title": "西岗区站北精装两室",
        "region_code": "210203",
        "community": "站北新居",
        "address": "西岗区长江路 210 号",
        "metro_line": "2",
        "walk_minutes": 6,
        "rooms": 2,
        "halls": 1,
        "baths": 1,
        "area": Decimal("82.0"),
        "floor": 3,
        "total_floor": 7,
        "orientation": "south",
        "decoration": "fine",
        "house_type": "new",
        "rent_type": "whole",
        "has_elevator": False,
        "rent": 290000,
        "deposit": 290000,
    },
    {
        "title": "金州区海景一室公寓",
        "region_code": "210213",
        "community": "金州海景苑",
        "address": "金州区滨海路 1 号",
        "metro_line": "3",
        "walk_minutes": 20,
        "rooms": 1,
        "halls": 1,
        "baths": 1,
        "area": Decimal("40.0"),
        "floor": 16,
        "total_floor": 28,
        "orientation": "southeast",
        "decoration": "fine",
        "house_type": "loft",
        "rent_type": "whole",
        "has_elevator": True,
        "rent": 160000,
        "deposit": 160000,
    },
    {
        "title": "旅顺口区安静两室整租",
        "region_code": "210212",
        "community": "旅顺佳苑",
        "address": "旅顺口区黄河路 22 号",
        "metro_line": "12",
        "walk_minutes": 18,
        "rooms": 2,
        "halls": 2,
        "baths": 1,
        "area": Decimal("95.0"),
        "floor": 4,
        "total_floor": 11,
        "orientation": "west",
        "decoration": "simple",
        "house_type": "townhouse",
        "rent_type": "whole",
        "has_elevator": False,
        "rent": 200000,
        "deposit": 200000,
    },
    {
        "title": "普兰店中心广场三室整租",
        "region_code": "210214",
        "community": "中心嘉园",
        "address": "普兰店区世纪路 5 号",
        "metro_line": "13",
        "walk_minutes": 15,
        "rooms": 3,
        "halls": 2,
        "baths": 2,
        "area": Decimal("120.0"),
        "floor": 8,
        "total_floor": 17,
        "orientation": "south",
        "decoration": "fine",
        "house_type": "apartment",
        "rent_type": "whole",
        "has_elevator": True,
        "rent": 260000,
        "deposit": 260000,
    },
]


def _password_hash() -> str:
    return hash_password(PASSWORD)


def _ensure_user(db: Session, account: str, role: str, nickname: str) -> User:
    existing = db.execute(select(User).where(User.account == account)).scalar_one_or_none()
    if existing is not None:
        return existing
    user = User(
        account=account,
        password_hash=_password_hash(),
        role=role,
        nickname=nickname,
        phone="13800138000" if role != "admin" else None,
    )
    db.add(user)
    db.flush()
    return user


def _ensure_qualification(db: Session, user: User, status: str) -> MerchantQualification:
    existing = db.execute(
        select(MerchantQualification).where(MerchantQualification.user_id == user.id)
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    record = MerchantQualification(
        user_id=user.id,
        legal_name=f"{user.nickname}房屋中介有限公司",
        shop_name=f"{user.nickname}的门店",
        contact_phone="13800138000",
        shop_intro="本地十年门店，主营整租与合租公寓。",
        status=status,
        submitted_at=datetime.now(UTC),
    )
    if status == "approved":
        record.reviewed_at = datetime.now(UTC)
    db.add(record)
    db.flush()

    for index, file_type in enumerate(("business_license", "legal_id")):
        key = f"qualifications/{user.id}/seed-{index}.jpg"
        _ensure_media_file(key)
        db.add(
            QualificationFile(
                qualification_id=record.id,
                file_type=file_type,
                object_key=key,
                file_name=f"{file_type}.jpg",
                sort=index,
            )
        )
    db.flush()
    return record


def _ensure_listings(db: Session, merchant: User) -> list[Listing]:
    created: list[Listing] = []
    for spec in LISTINGS:
        existing = db.execute(
            select(Listing).where(
                Listing.merchant_id == merchant.id, Listing.title == spec["title"]
            )
        ).scalar_one_or_none()
        if existing is not None:
            created.append(existing)
            continue

        listing = Listing(
            merchant_id=merchant.id,
            description=(
                f"{spec['title']}，采光通透，家电家具齐全，交通便利，"
                "周边生活配套成熟，随时可以看房。"
            ),
            facilities={
                "bed": ["bed", "wardrobe", "air_conditioner"],
                "public": ["wifi", "washer", "fridge"],
            },
            service_fee_rate=Decimal("0.050"),
            available_date=date.today() + timedelta(days=7),
            min_lease_months=6,
            payment_method="monthly",
            viewing_method="appointment",
            parking="地面车位",
            status="online",
            published_at=datetime.now(UTC),
            **spec,
        )
        db.add(listing)
        db.flush()

        for index in range(2):
            key = f"listings/{merchant.id}/{listing.id}-{index}.jpg"
            _ensure_media_file(key)
            db.add(
                ListingImage(
                    listing_id=listing.id,
                    object_key=key,
                    sort=index,
                    is_cover=index == 0,
                )
            )
        created.append(listing)
    db.flush()
    return created


def _ensure_order(
    db: Session,
    *,
    tenant: User,
    merchant: User,
    listing: Listing,
    status: str,
    order_no: str,
) -> Order:
    existing = db.execute(select(Order).where(Order.order_no == order_no)).scalar_one_or_none()
    if existing is not None:
        return existing

    service_fee = int(Decimal(listing.rent) * Decimal("0.050"))
    order = Order(
        order_no=order_no,
        tenant_id=tenant.id,
        merchant_id=merchant.id,
        listing_id=listing.id,
        snapshot={"title": listing.title, "rent": listing.rent},
        rent=listing.rent,
        months=12,
        deposit=listing.deposit,
        service_fee=service_fee,
        total_amount=listing.rent * 12 + listing.deposit + service_fee,
        contact_phone="13800138000",
        status=status,
        check_in_date=date.today() + timedelta(days=14),
    )
    db.add(order)
    db.flush()
    db.add(
        OrderStatusLog(
            order_id=order.id,
            from_status=None,
            to_status="pending",
            operator_id=tenant.id,
            operator_type="user",
        )
    )
    if status == "pending":
        listing.status = "locked"
    db.flush()
    return order


def _reset(db: Session) -> None:
    for model in (
        AiMessage,
        AiSession,
        Notification,
        Payment,
        OrderStatusLog,
        Order,
        Favorite,
        ListingImage,
        Listing,
        QualificationReview,
        QualificationFile,
        MerchantQualification,
        PriceStat,
    ):
        db.execute(delete(model))
    db.commit()
    print("已清空业务数据（账号与房源按账号重建时可复用）")


def seed(db: Session) -> None:
    tenants = [
        _ensure_user(db, account, "tenant", f"租客{index + 1}")
        for index, account in enumerate(TENANTS)
    ]
    merchants = [
        _ensure_user(db, account, "merchant", f"商家{index + 1}")
        for index, account in enumerate(MERCHANTS)
    ]
    admins = [
        _ensure_user(db, account, "admin", f"管理员{index + 1}")
        for index, account in enumerate(ADMINS)
    ]
    db.commit()

    # 2 条待审资质：merchant01 已通过（用于能上架），merchant02 待审
    _ensure_qualification(db, merchants[0], "approved")
    _ensure_qualification(db, merchants[1], "pending")
    db.commit()

    listings = _ensure_listings(db, merchants[0])
    db.commit()

    # 若干订单：一条待确认、一条已确认
    _ensure_order(
        db,
        tenant=tenants[0],
        merchant=merchants[0],
        listing=listings[0],
        status="pending",
        order_no="RH20261201-000001",
    )
    _ensure_order(
        db,
        tenant=tenants[1],
        merchant=merchants[0],
        listing=listings[1],
        status="confirmed",
        order_no="RH20261201-000002",
    )
    db.commit()

    print("种子数据就绪：")
    print(
        f"  账号：{len(tenants)} 租客 / {len(merchants)} 商家 / {len(admins)} 管理员，"
        f"密码 {PASSWORD}"
    )
    print(f"  房源：{len(listings)} 套（在架）")
    print("  资质：merchant01 已通过，merchant02 待审核")
    print("  订单：2 条（1 待确认、1 已确认）")


def main() -> int:
    parser = argparse.ArgumentParser(description="灌入种子数据")
    parser.add_argument("--reset", action="store_true", help="先清空业务数据")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.reset:
            _reset(db)
        seed(db)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
