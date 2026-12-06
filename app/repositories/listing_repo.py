"""房源数据访问。软删除过滤统一在这里，service 不再各写各的。"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.models.listing import Favorite, Listing, ListingImage
from app.models.user import User

_WRITE_FIELDS = (
    "title",
    "description",
    "region_code",
    "community",
    "address",
    "metro_line",
    "walk_minutes",
    "rooms",
    "halls",
    "baths",
    "area",
    "floor",
    "total_floor",
    "orientation",
    "decoration",
    "house_type",
    "rent_type",
    "has_elevator",
    "facilities",
    "rent",
    "deposit",
    "available_date",
    "min_lease_months",
    "payment_method",
    "viewing_method",
    "parking",
)


def get(db: Session, listing_id: int, *, include_deleted: bool = False) -> Listing | None:
    stmt = select(Listing).where(Listing.id == listing_id)
    if not include_deleted:
        stmt = stmt.where(Listing.deleted_at.is_(None))
    return db.execute(stmt).scalar_one_or_none()


def create(db: Session, merchant_id: int, data: dict[str, object]) -> Listing:
    listing = Listing(merchant_id=merchant_id, **data)
    db.add(listing)
    db.flush()
    return listing


def update_fields(db: Session, listing: Listing, data: dict[str, object]) -> Listing:
    for key, value in data.items():
        if key in _WRITE_FIELDS:
            setattr(listing, key, value)
    listing.updated_at = datetime.now(UTC)
    db.flush()
    return listing


def set_status(db: Session, listing: Listing, status: str) -> None:
    listing.status = status
    listing.updated_at = datetime.now(UTC)
    if status == "online" and listing.published_at is None:
        listing.published_at = datetime.now(UTC)
    db.flush()


def soft_delete(db: Session, listing: Listing) -> None:
    listing.deleted_at = datetime.now(UTC)
    db.flush()


def count_by_merchant(db: Session, merchant_id: int) -> int:
    return int(
        db.execute(
            select(func.count())
            .select_from(Listing)
            .where(Listing.merchant_id == merchant_id, Listing.deleted_at.is_(None))
        ).scalar_one()
    )


def online_ids_by_merchant(db: Session, merchant_id: int) -> list[int]:
    rows = db.execute(
        select(Listing.id).where(
            Listing.merchant_id == merchant_id,
            Listing.status == "online",
            Listing.deleted_at.is_(None),
        )
    ).scalars()
    return list(rows)


def offline_all_online(db: Session, merchant_id: int) -> int:
    """批量把某商家名下 online 房源置 offline，返回受影响行数。"""
    result = db.execute(
        update(Listing)
        .where(
            Listing.merchant_id == merchant_id,
            Listing.status == "online",
            Listing.deleted_at.is_(None),
        )
        .values(status="offline", updated_at=datetime.now(UTC))
    )
    return int(result.rowcount or 0)


# ------------------------------------------------------------------ 图片


def replace_images(db: Session, listing_id: int, object_keys: list[str]) -> None:
    """整体覆盖图集，第一张为封面。"""
    db.execute(delete(ListingImage).where(ListingImage.listing_id == listing_id))
    for index, key in enumerate(object_keys):
        db.add(
            ListingImage(
                listing_id=listing_id,
                object_key=key,
                sort=index,
                is_cover=index == 0,
            )
        )
    db.flush()


def images_of(db: Session, listing_ids: list[int]) -> dict[int, list[ListingImage]]:
    if not listing_ids:
        return {}
    rows = db.execute(
        select(ListingImage)
        .where(ListingImage.listing_id.in_(listing_ids))
        .order_by(ListingImage.listing_id, ListingImage.sort)
    ).scalars()
    grouped: dict[int, list[ListingImage]] = {}
    for image in rows:
        grouped.setdefault(image.listing_id, []).append(image)
    return grouped


def image_count(db: Session, listing_id: int) -> int:
    return int(
        db.execute(
            select(func.count())
            .select_from(ListingImage)
            .where(ListingImage.listing_id == listing_id)
        ).scalar_one()
    )


def cover_of(db: Session, listing_id: int) -> ListingImage | None:
    return db.execute(
        select(ListingImage)
        .where(ListingImage.listing_id == listing_id)
        .order_by(ListingImage.sort)
        .limit(1)
    ).scalar_one_or_none()


# ------------------------------------------------------------------ 收藏


def is_favorited(db: Session, user_id: int, listing_id: int) -> bool:
    return (
        db.execute(
            select(Favorite.user_id).where(
                Favorite.user_id == user_id, Favorite.listing_id == listing_id
            )
        ).scalar_one_or_none()
        is not None
    )


def add_favorite(db: Session, user_id: int, listing_id: int) -> bool:
    """返回是否新插入（重复收藏返回 False）。"""
    if is_favorited(db, user_id, listing_id):
        return False
    db.add(Favorite(user_id=user_id, listing_id=listing_id))
    db.flush()
    return True


def remove_favorite(db: Session, user_id: int, listing_id: int) -> bool:
    row = db.execute(
        select(Favorite).where(Favorite.user_id == user_id, Favorite.listing_id == listing_id)
    ).scalar_one_or_none()
    if row is None:
        return False
    db.delete(row)
    db.flush()
    return True


def favorites_of(
    db: Session,
    user_id: int,
    *,
    limit: int | None = None,
    before: tuple[datetime, int] | None = None,
) -> list[Favorite]:
    stmt = select(Favorite).where(Favorite.user_id == user_id)
    if before is not None:
        created_at, last_listing_id = before
        stmt = stmt.where(
            (Favorite.created_at < created_at)
            | ((Favorite.created_at == created_at) & (Favorite.listing_id < last_listing_id))
        )
    stmt = stmt.order_by(Favorite.created_at.desc(), Favorite.listing_id.desc())
    if limit is not None:
        stmt = stmt.limit(limit + 1)
    return list(db.execute(stmt).scalars())


def listings_by_ids(db: Session, ids: list[int]) -> dict[int, Listing]:
    if not ids:
        return {}
    rows = db.execute(
        select(Listing).where(Listing.id.in_(ids), Listing.deleted_at.is_(None))
    ).scalars()
    return {row.id: row for row in rows}


# ------------------------------------------------------------------ 商家摘要


def merchant_brief(db: Session, merchant_id: int) -> tuple[User | None, int]:
    user = db.execute(
        select(User).where(User.id == merchant_id, User.deleted_at.is_(None))
    ).scalar_one_or_none()
    return user, count_by_merchant(db, merchant_id)


def area_decimal(value: float) -> Decimal:
    return Decimal(str(round(value, 1)))


def available_date_or_none(value: date | None) -> date | None:
    return value


__all__ = [
    "add_favorite",
    "area_decimal",
    "available_date_or_none",
    "count_by_merchant",
    "cover_of",
    "create",
    "favorites_of",
    "get",
    "image_count",
    "images_of",
    "is_favorited",
    "listings_by_ids",
    "merchant_brief",
    "offline_all_online",
    "online_ids_by_merchant",
    "remove_favorite",
    "replace_images",
    "set_status",
    "soft_delete",
    "update_fields",
]


# ------------------------------------------------------------------ 状态条件更新

def _touch() -> dict[str, object]:
    return {"updated_at": datetime.now(UTC)}


def _update_status(db: Session, listing_id: int, from_status: str, to_status: str) -> bool:
    result = db.execute(
        update(Listing)
        .where(
            Listing.id == listing_id,
            Listing.status == from_status,
            Listing.deleted_at.is_(None),
        )
        .values(status=to_status, **_touch())
    )
    return bool(result.rowcount)


def lock_listing(db: Session, listing_id: int) -> bool:
    """online → locked，返回是否抢到。"""
    return _update_status(db, listing_id, "online", "locked")


def rent_listing(db: Session, listing_id: int) -> bool:
    """locked → rented（订单接单）。"""
    return _update_status(db, listing_id, "locked", "rented")


def unlock_listing(db: Session, listing_id: int) -> bool:
    """locked → online（订单关闭释放房源）。"""
    return _update_status(db, listing_id, "locked", "online")
