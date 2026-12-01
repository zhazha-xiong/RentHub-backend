"""房源、收藏与字典路由（02 第 3.2、3.3 节）。只做参数校验与编排。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response, status

from app.core.deps import CurrentUser, DbDep, OptionalUser
from app.core.errors import AppError, ErrorCode
from app.schemas.listing import (
    FiltersResp,
    ListingDetail,
    ListingPage,
    ListingPatchReq,
    ListingStatusReq,
    ListingWriteReq,
    Sort,
)
from app.services import listing_service, search_service

router = APIRouter(prefix="/listings", tags=["listings"])
favorites_router = APIRouter(prefix="/favorites", tags=["favorites"])
meta_router = APIRouter(prefix="/meta", tags=["meta"])

_NO_CONTENT = status.HTTP_204_NO_CONTENT


@meta_router.get("/filters", response_model=FiltersResp, summary="筛选字典")
def get_filters() -> FiltersResp:
    return listing_service.filters_dict()


@router.get("", response_model=ListingPage, summary="房源列表（只有 online）")
def list_listings(
    db: DbDep,
    keyword: str | None = None,
    region: str | None = None,
    metro_line: str | None = None,
    rent_min: int | None = Query(default=None, ge=0),
    rent_max: int | None = Query(default=None, ge=0),
    rooms: str | None = None,
    rent_type: str | None = None,
    house_type: str | None = None,
    orientation: str | None = None,
    has_elevator: bool | None = None,
    near_metro: bool | None = None,
    sort: Sort = "composite",
    limit: int = Query(default=20, ge=1, description="超过 50 按 50 处理"),
    cursor: str | None = None,
) -> ListingPage:
    filters = search_service.SearchFilters(
        keyword=keyword,
        region=region,
        metro_line=metro_line,
        rent_min=rent_min,
        rent_max=rent_max,
        rooms=rooms,
        rent_type=rent_type,
        house_type=house_type,
        orientation=orientation,
        has_elevator=has_elevator,
        near_metro=near_metro,
    )
    return listing_service.list_listings(db, filters, sort=sort, limit=limit, cursor=cursor)


@router.get("/mine", response_model=ListingPage, summary="我的房源（商家，全部状态）")
def list_mine(
    db: DbDep,
    user: CurrentUser,
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None,
) -> ListingPage:
    _require_merchant(user)
    return listing_service.list_own(db, user.id, limit=limit, cursor=cursor)  # type: ignore[attr-defined]


@router.get("/{listing_id}", response_model=ListingDetail, summary="房源详情")
def get_listing(db: DbDep, listing_id: int, viewer: OptionalUser = None) -> ListingDetail:
    if viewer is None:
        return listing_service.get_detail(db, listing_id, None, None)
    return listing_service.get_detail(db, listing_id, viewer.id, viewer.role)  # type: ignore[attr-defined]


@router.post(
    "",
    response_model=ListingDetail,
    status_code=status.HTTP_201_CREATED,
    summary="新建房源草稿",
)
def create_listing(db: DbDep, user: CurrentUser, payload: ListingWriteReq) -> ListingDetail:
    _require_merchant(user)
    return listing_service.create_listing(db, user.id, payload)  # type: ignore[attr-defined]


@router.put("/{listing_id}", response_model=ListingDetail, summary="整体更新房源")
def update_listing(
    db: DbDep, user: CurrentUser, listing_id: int, payload: ListingWriteReq
) -> ListingDetail:
    _require_merchant(user)
    return listing_service.update_listing(db, user.id, listing_id, payload)  # type: ignore[attr-defined]


@router.patch("/{listing_id}", response_model=ListingDetail, summary="局部更新房源")
def patch_listing(
    db: DbDep, user: CurrentUser, listing_id: int, payload: ListingPatchReq
) -> ListingDetail:
    _require_merchant(user)
    return listing_service.patch_listing(db, user.id, listing_id, payload)  # type: ignore[attr-defined]


@router.delete("/{listing_id}", status_code=_NO_CONTENT, summary="删除房源（软删除）")
def delete_listing(db: DbDep, user: CurrentUser, listing_id: int) -> Response:
    """商家本人或管理员可删；软删除只置 deleted_at，订单快照保留。"""
    listing_service.delete_listing(db, listing_id, viewer=user)  # type: ignore[arg-type]
    return Response(status_code=_NO_CONTENT)


@router.patch("/{listing_id}/status", status_code=_NO_CONTENT, summary="上架 / 下架")
def change_status(
    db: DbDep, user: CurrentUser, listing_id: int, payload: ListingStatusReq
) -> Response:
    _require_merchant(user)
    listing_service.change_status(db, user.id, listing_id, payload.status)  # type: ignore[attr-defined]
    return Response(status_code=_NO_CONTENT)


@favorites_router.get("", response_model=ListingPage, summary="我的收藏")
def list_favorites(db: DbDep, user: CurrentUser) -> ListingPage:
    return listing_service.list_favorites(db, user.id)  # type: ignore[attr-defined]


@favorites_router.post("/{listing_id}", status_code=_NO_CONTENT, summary="收藏（幂等）")
def add_favorite(db: DbDep, user: CurrentUser, listing_id: int) -> Response:
    listing_service.add_favorite(db, user.id, listing_id)  # type: ignore[attr-defined]
    return Response(status_code=_NO_CONTENT)


@favorites_router.delete("/{listing_id}", status_code=_NO_CONTENT, summary="取消收藏（幂等）")
def remove_favorite(db: DbDep, user: CurrentUser, listing_id: int) -> Response:
    listing_service.remove_favorite(db, user.id, listing_id)  # type: ignore[attr-defined]
    return Response(status_code=_NO_CONTENT)


def _require_merchant(user: object) -> None:
    if getattr(user, "role", None) != "merchant":
        raise AppError(ErrorCode.AUTH_FORBIDDEN, "该操作仅限商家")
