"""房源的业务规则与事务边界（02 第 3.2 节）。

- 新建一律 `draft`；只有 `draft`/`offline` 可改全部字段，`locked`/`rented` 只允许改图片与描述。
- 上架要求资质 `approved` 且图片 ≥ 1。
- 列表只出 `online`；详情对非商家本人隐藏非 online 房源。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.constants.dicts import (
    BED_FACILITIES,
    COMPLETENESS_FIELD_COUNT,
    DECORATIONS,
    FACILITY_CODE_TO_NAME,
    HOUSE_TYPES,
    METRO_LINES,
    ORIENTATIONS,
    PAYMENT_METHODS,
    PUBLIC_FACILITIES,
    REGION_NAME_BY_CODE,
    REGIONS,
    RENT_BUCKETS,
    RENT_TYPES,
    VIEWING_METHODS,
)
from app.core.errors import AppError, ErrorCode
from app.core.storage import public_url
from app.models.listing import Listing
from app.repositories import listing_repo
from app.schemas.listing import (
    CodeName,
    FacilitiesOut,
    FiltersResp,
    ListingCard,
    ListingDetail,
    ListingFacilities,
    ListingPage,
    ListingPageStats,
    ListingPatchReq,
    ListingSpec,
    ListingWriteReq,
    MerchantBrief,
    MerchantListingCard,
    MerchantListingPage,
    MetroOut,
    PriceOut,
    RentBucketOut,
)
from app.services import qualification_service, search_service

#: 这两种状态只允许改图片与描述
_MEDIA_ONLY_STATUS = ("locked", "rented")
_EDITABLE_FULL = ("draft", "offline")

_ORIENTATION_NAME_BY_CODE = {item.code: item.name for item in ORIENTATIONS}
_DECORATION_NAME_BY_CODE = {item.code: item.name for item in DECORATIONS}
_HOUSE_TYPE_NAME_BY_CODE = {item.code: item.name for item in HOUSE_TYPES}
_PAYMENT_METHOD_NAME_BY_CODE = {item.code: item.name for item in PAYMENT_METHODS}
_VIEWING_METHOD_NAME_BY_CODE = {item.code: item.name for item in VIEWING_METHODS}


def _published_label(published_at: datetime | None, status: str) -> str:
    if published_at is None:
        return "在租" if status == "online" else "待上架"
    now = datetime.now(published_at.tzinfo or UTC)
    days = max(int((now - published_at).total_seconds() // 86400), 0)
    if days == 0:
        return "今天上架"
    if days == 1:
        return "昨天上架"
    if days <= 30:
        return f"{days} 天前上架"
    return "近期在架"


# ------------------------------------------------------------------ 字典


def filters_dict() -> FiltersResp:
    return FiltersResp(
        regions=[CodeName(code=item.code, name=item.name) for item in REGIONS],
        metro_lines=[CodeName(code=item.code, name=item.name) for item in METRO_LINES],
        house_types=[CodeName(code=item.code, name=item.name) for item in HOUSE_TYPES],
        orientations=[CodeName(code=item.code, name=item.name) for item in ORIENTATIONS],
        rent_buckets=[
            RentBucketOut(min=item.min, max=item.max) for item in RENT_BUCKETS
        ],
        facilities=FacilitiesOut(
            bed=[CodeName(code=item.code, name=item.name) for item in BED_FACILITIES],
            public=[CodeName(code=item.code, name=item.name) for item in PUBLIC_FACILITIES],
        ),
    )


def _decorations() -> list[CodeName]:
    return [CodeName(code=item.code, name=item.name) for item in DECORATIONS]


def _payment_methods() -> list[CodeName]:
    return [CodeName(code=item.code, name=item.name) for item in PAYMENT_METHODS]


def _viewing_methods() -> list[CodeName]:
    return [CodeName(code=item.code, name=item.name) for item in VIEWING_METHODS]


def _rent_type_name(code: str) -> str:
    for item in RENT_TYPES:
        if item.code == code:
            return item.name
    return code


# ------------------------------------------------------------------ 卡片拼装


def _layout(listing: Listing) -> str:
    """卡片上的户型串，按 02 只拼「室」与「厅」，如 2室1厅；卫数在详情规格里给。"""
    parts = [f"{listing.rooms}室"]
    if listing.halls:
        parts.append(f"{listing.halls}厅")
    return "".join(parts)


def _floor_desc(listing: Listing) -> str | None:
    if listing.floor is None:
        return None
    if listing.total_floor is None:
        return f"{listing.floor}层"
    return f"{listing.floor}/{listing.total_floor} 层"


def _tags(listing: Listing) -> list[str]:
    tags: list[str] = []
    if listing.metro_line and listing.walk_minutes is not None and listing.walk_minutes <= 15:
        tags.append("近地铁")
    if listing.has_elevator:
        tags.append("有电梯")
    if listing.decoration == "fine":
        tags.append("精装")
    return tags


def _facility_names(raw: dict[str, Any] | None) -> ListingFacilities:
    data = raw or {}
    bed = [FACILITY_CODE_TO_NAME.get(item, item) for item in data.get("bed", [])]
    public = [FACILITY_CODE_TO_NAME.get(item, item) for item in data.get("public", [])]
    return ListingFacilities(bed=bed, public=public)


def _card(listing: Listing, covers: dict[int, str | None]) -> ListingCard:
    return ListingCard(
        id=listing.id,
        title=listing.title,
        cover=covers.get(listing.id),
        region_name=REGION_NAME_BY_CODE.get(listing.region_code, listing.region_code),
        community=listing.community,
        layout=_layout(listing),
        area=float(listing.area),
        floor_desc=_floor_desc(listing),
        rent=listing.rent,
        tags=_tags(listing),
        orientation_name=(
            _ORIENTATION_NAME_BY_CODE.get(listing.orientation, listing.orientation)
            if listing.orientation
            else None
        ),
        decoration_name=(
            _DECORATION_NAME_BY_CODE.get(listing.decoration, listing.decoration)
            if listing.decoration
            else None
        ),
        published_at=listing.published_at.isoformat() if listing.published_at else None,
        published_label=_published_label(listing.published_at, listing.status),
    )


def _covers(db: Session, listings: list[Listing]) -> dict[int, str | None]:
    grouped = listing_repo.images_of(db, [item.id for item in listings])
    return {
        listing_id: (public_url(images[0].object_key) if images else None)
        for listing_id, images in grouped.items()
    }


def _service_fee(listing: Listing) -> int:
    """详情页展示的单月服务费：rent × 费率。订单总额里的服务费按 02 再乘月数。"""
    return int(round(listing.rent * float(listing.service_fee_rate)))


def _site_stats(db: Session) -> ListingPageStats:
    now = datetime.now(UTC)
    day_ago = now.replace(hour=0, minute=0, second=0, microsecond=0)
    total_online = int(
        db.execute(
            select(func.count(Listing.id)).where(
                Listing.deleted_at.is_(None), Listing.status == "online"
            )
        ).scalar_one()
    )
    today_new = int(
        db.execute(
            select(func.count(Listing.id)).where(
                Listing.deleted_at.is_(None),
                Listing.status == "online",
                Listing.published_at >= day_ago,
            )
        ).scalar_one()
    )
    return ListingPageStats(total=total_online, today_new=today_new)


def to_page(db: Session, result: search_service.SearchResult) -> ListingPage:
    covers = _covers(db, result.listings)
    return ListingPage(
        items=[_card(item, covers) for item in result.listings],
        next_cursor=result.next_cursor,
        total=result.total,
        stats=_site_stats(db),
    )


def to_detail(db: Session, listing: Listing) -> ListingDetail:
    merchant, listing_count = listing_repo.merchant_brief(db, listing.merchant_id)
    verification = qualification_service.statuses_for_users(db, [listing.merchant_id])
    grouped = listing_repo.images_of(db, [listing.id]).get(listing.id, [])
    images = [url for url in (public_url(item.object_key) for item in grouped) if url]

    card = _card(listing, {listing.id: images[0] if images else None})
    return ListingDetail(
        **card.model_dump(),
        description=listing.description,
        address=listing.address,
        metro=(
            MetroOut(line=listing.metro_line, walk_minutes=listing.walk_minutes or 0)
            if listing.metro_line
            else None
        ),
        spec=ListingSpec(
            rooms=listing.rooms,
            halls=listing.halls,
            baths=listing.baths,
            floor=listing.floor,
            total_floor=listing.total_floor,
            orientation=listing.orientation,
            decoration=listing.decoration,
            house_type=listing.house_type,
            rent_type=listing.rent_type,
            available_date=listing.available_date.isoformat(),
            min_lease_months=listing.min_lease_months,
        ),
        facilities=_facility_names(listing.facilities),
        images=images,
        price=PriceOut(
            rent=listing.rent,
            deposit=listing.deposit,
            service_fee=_service_fee(listing),
        ),
        merchant=MerchantBrief(
            id=listing.merchant_id,
            name=(merchant.nickname if merchant else "未知商家"),
            listing_count=listing_count,
            verified=verification.get(listing.merchant_id) == "approved",
        ),
        status=listing.status,
        payment_method=listing.payment_method,
        viewing_method=listing.viewing_method,
        parking=listing.parking,
    )


# ------------------------------------------------------------------ 列表与详情


def list_listings(
    db: Session,
    filters: search_service.SearchFilters,
    *,
    sort: str = "composite",
    limit: int = 20,
    cursor: str | None = None,
) -> ListingPage:
    result = search_service.search(db, filters, sort=sort, limit=limit, cursor=cursor)
    return to_page(db, result)


def list_own(
    db: Session,
    merchant_id: int,
    *,
    status: str | None = None,
    keyword: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> MerchantListingPage:
    """商家自己的房源管理：全部状态都可见，带状态字段与聚合计数。"""
    limit = max(1, min(limit, 50))
    base_where = [Listing.merchant_id == merchant_id, Listing.deleted_at.is_(None)]
    count_rows = db.execute(
        select(Listing.status, func.count()).where(*base_where).group_by(Listing.status)
    ).all()
    counts: dict[str, int] = {str(st): int(cnt) for st, cnt in count_rows}
    counts["all"] = sum(counts.values())

    stmt = select(Listing).where(*base_where)
    if status:
        stmt = stmt.where(Listing.status == status)
    if keyword:
        pattern = f"%{keyword}%"
        stmt = stmt.where(
            or_(Listing.title.ilike(pattern), Listing.community.ilike(pattern))
        )
    if cursor:
        key = search_service.SortKey.decode(cursor)
        stmt = stmt.where(
            (Listing.updated_at < key.primary)
            | ((Listing.updated_at == key.primary) & (Listing.id < key.id))
        )
    stmt = stmt.order_by(Listing.updated_at.desc(), Listing.id.desc())
    rows = list(db.execute(stmt.limit(limit + 1)).scalars())
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        tail = rows[-1]
        next_cursor = search_service.SortKey(
            primary=tail.updated_at.isoformat(), id=tail.id
        ).encode()
    covers = _covers(db, rows)
    return MerchantListingPage(
        items=[
            MerchantListingCard(
                **_card(item, covers).model_dump(),
                status=item.status,
                view_count=item.view_count,
                favorite_count=item.favorite_count,
            )
            for item in rows
        ],
        next_cursor=next_cursor,
        counts=counts,
    )


def get_detail(
    db: Session, listing_id: int, viewer_id: int | None, viewer_role: str | None
) -> ListingDetail:
    listing = listing_repo.get(db, listing_id)
    if listing is None:
        raise AppError(ErrorCode.LISTING_NOT_FOUND, "房源不存在")
    is_owner = viewer_role == "merchant" and viewer_id == listing.merchant_id
    if listing.status != "online" and not is_owner and viewer_role != "admin":
        raise AppError(ErrorCode.LISTING_NOT_FOUND, "房源不存在")
    return to_detail(db, listing)


# ------------------------------------------------------------------ 写


def _write_fields(payload: ListingWriteReq) -> dict[str, Any]:
    data = payload.model_dump(exclude={"images"}, exclude_none=True)
    if "facilities" in data and data["facilities"] is not None:
        data["facilities"] = {
            "bed": payload.facilities.bed if payload.facilities else [],
            "public": payload.facilities.public if payload.facilities else [],
        }
    return data


def create_listing(db: Session, merchant_id: int, payload: ListingWriteReq) -> ListingDetail:
    qualification_service.ensure_approved(db, merchant_id)

    images = payload.images or []
    if len(images) > 12:
        raise AppError(ErrorCode.UPLOAD_LIMIT, "图片最多 12 张")

    data = _write_fields(payload)
    listing = listing_repo.create(db, merchant_id, data)
    listing_repo.set_status(db, listing, "draft")
    listing_repo.replace_images(db, listing.id, images)
    db.commit()
    db.refresh(listing)
    return to_detail(db, listing)


def update_listing(
    db: Session, merchant_id: int, listing_id: int, payload: ListingWriteReq
) -> ListingDetail:
    listing = _own_listing(db, merchant_id, listing_id)

    # locked/rented：只允许改图片与描述，其余字段动了就是 409
    if listing.status in _MEDIA_ONLY_STATUS:
        touched = set(payload.model_fields_set) - {"images", "description"}
        if touched:
            raise AppError(
                ErrorCode.LISTING_STATUS_INVALID,
                "当前状态只允许修改图片与描述",
                {"status": listing.status, "fields": sorted(touched)},
            )

    images = payload.images
    if images is not None and len(images) > 12:
        raise AppError(ErrorCode.UPLOAD_LIMIT, "图片最多 12 张")

    if listing.status in _MEDIA_ONLY_STATUS:
        if payload.description is not None:
            listing.description = payload.description
            listing.updated_at = datetime.now(UTC)
            db.flush()
    else:
        listing_repo.update_fields(db, listing, _write_fields(payload))

    if images is not None:
        listing_repo.replace_images(db, listing.id, images)
    db.commit()
    db.refresh(listing)
    return to_detail(db, listing)


#: 各状态下 PATCH 允许修改的字段。状态判定先于字段校验。
_PATCH_ALLOWED: dict[str, frozenset[str] | None] = {
    "draft": None,  # None 表示任意字段
    "offline": None,
    "online": frozenset({"description", "images"}),
    "locked": frozenset({"description", "images"}),
    "rented": frozenset({"description", "images"}),
}


def patch_listing(
    db: Session, merchant_id: int, listing_id: int, payload: ListingPatchReq
) -> ListingDetail:
    """局部更新：先判状态允许哪些字段，再看实际传了哪些，任一越界整单拒绝。"""
    listing = _own_listing(db, merchant_id, listing_id)

    allowed = _PATCH_ALLOWED.get(listing.status, frozenset({"description", "images"}))
    touched = set(payload.model_fields_set)
    if allowed is not None:
        rejected = sorted(touched - allowed)
        if rejected:
            raise AppError(
                ErrorCode.LISTING_STATUS_INVALID,
                "当前状态不允许修改这些字段",
                {"status": listing.status, "fields": rejected},
            )

    if payload.images is not None and len(payload.images) > 12:
        raise AppError(ErrorCode.UPLOAD_LIMIT, "图片最多 12 张")

    if payload.region_code is not None:
        from app.constants.dicts import REGION_NAME_BY_CODE

        if payload.region_code not in REGION_NAME_BY_CODE:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "参数校验失败",
                {"fields": {"region_code": "区域编码不在字典内"}},
            )

    data: dict[str, Any] = {}
    for key in touched - {"images"}:
        value = getattr(payload, key)
        if key == "facilities":
            value = {
                "bed": payload.facilities.bed if payload.facilities else [],
                "public": payload.facilities.public if payload.facilities else [],
            }
        data[key] = value
    if data:
        listing_repo.update_fields(db, listing, data)
    if payload.images is not None:
        listing_repo.replace_images(db, listing.id, payload.images)
    db.commit()
    db.refresh(listing)
    return to_detail(db, listing)


def change_status(
    db: Session, merchant_id: int, listing_id: int, target: str
) -> None:
    listing = _own_listing(db, merchant_id, listing_id)

    if listing.status in _MEDIA_ONLY_STATUS:
        raise AppError(
            ErrorCode.LISTING_STATUS_INVALID,
            "已被订单锁定的房源不能手工切换状态",
            {"status": listing.status},
        )
    if target == "online":
        if listing.status not in ("draft", "offline"):
            raise AppError(
                ErrorCode.LISTING_STATUS_INVALID,
                "当前状态不能上架",
                {"status": listing.status},
            )
        qualification_service.ensure_approved(db, merchant_id)
        if listing_repo.image_count(db, listing.id) < 1:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "上架前至少上传 1 张图片",
                {"fields": {"images": "至少 1 张"}},
            )
        listing_repo.set_status(db, listing, "online")
    elif target == "offline":
        if listing.status != "online":
            raise AppError(
                ErrorCode.LISTING_STATUS_INVALID,
                "只有已上架房源可以下架",
                {"status": listing.status},
            )
        listing_repo.set_status(db, listing, "offline")
    db.commit()


def delete_listing(db: Session, listing_id: int, viewer: object) -> None:
    """软删除：只置 deleted_at，订单快照保留。

    商家只能删自己的房源，管理员可删任意房源；
    该房源存在 `pending` 或 `confirmed` 订单时拒绝，避免砸掉在途交易。
    """
    from app.repositories import order_repo

    listing = listing_repo.get(db, listing_id)
    if listing is None:
        raise AppError(ErrorCode.LISTING_NOT_FOUND, "房源不存在")

    role = getattr(viewer, "role", None)
    viewer_id = getattr(viewer, "id", None)
    if role != "admin" and not (role == "merchant" and viewer_id == listing.merchant_id):
        # 越权与不存在统一 404，避免探测
        raise AppError(ErrorCode.LISTING_NOT_FOUND, "房源不存在")

    active = order_repo.count_active_for_listing(db, listing.id)
    if active:
        raise AppError(
            ErrorCode.LISTING_STATUS_INVALID,
            "该房源有进行中的订单，不能删除",
            {"listing_id": listing.id, "active_orders": active},
        )

    listing_repo.soft_delete(db, listing)
    db.commit()


def _own_listing(db: Session, merchant_id: int, listing_id: int) -> Listing:
    listing = listing_repo.get(db, listing_id)
    if listing is None or listing.merchant_id != merchant_id:
        # 越权与不存在统一 404，避免探测
        raise AppError(ErrorCode.LISTING_NOT_FOUND, "房源不存在")
    return listing


# ------------------------------------------------------------------ 收藏


def list_favorites(
    db: Session,
    user_id: int,
    *,
    limit: int = 20,
    cursor: str | None = None,
) -> ListingPage:
    before = None
    if cursor:
        key = search_service.SortKey.decode(cursor)
        before = (datetime.fromisoformat(str(key.primary)), key.id)

    limit = max(1, min(limit, 50))
    favorites = listing_repo.favorites_of(db, user_id, limit=limit, before=before)
    next_cursor = None
    if len(favorites) > limit:
        favorites = favorites[:limit]
        tail = favorites[-1]
        next_cursor = search_service.SortKey(
            primary=tail.created_at.isoformat(), id=tail.listing_id
        ).encode()

    ids = [item.listing_id for item in favorites]
    mapping = listing_repo.listings_by_ids(db, ids)
    ordered = [mapping[item_id] for item_id in ids if item_id in mapping]
    covers = _covers(db, ordered)
    return ListingPage(items=[_card(item, covers) for item in ordered], next_cursor=next_cursor)


def add_favorite(db: Session, user_id: int, listing_id: int) -> None:
    listing = listing_repo.get(db, listing_id)
    if listing is None:
        raise AppError(ErrorCode.LISTING_NOT_FOUND, "房源不存在")
    if listing_repo.add_favorite(db, user_id, listing_id):
        listing.favorite_count = (listing.favorite_count or 0) + 1
    db.commit()


def remove_favorite(db: Session, user_id: int, listing_id: int) -> None:
    if listing_repo.remove_favorite(db, user_id, listing_id):
        listing = listing_repo.get(db, listing_id)
        if listing is not None and (listing.favorite_count or 0) > 0:
            listing.favorite_count -= 1
    db.commit()


__all__ = [
    "COMPLETENESS_FIELD_COUNT",
    "_decorations",
    "_payment_methods",
    "_rent_type_name",
    "_viewing_methods",
    "change_status",
    "create_listing",
    "datetime",
    "filters_dict",
    "get_detail",
    "list_favorites",
    "list_listings",
    "list_own",
    "update_listing",
]
