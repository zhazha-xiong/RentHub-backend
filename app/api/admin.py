"""管理员路由（02 第 3.8 节）。只做参数校验与编排，鉴权统一 admin。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status

from app.core.deps import AdminUser, DbDep, require_role
from app.schemas.admin import AdminListingPage, AdminOfflineReq, AdminUserPage
from app.services import admin_service

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_role("admin"))],
)

_NO_CONTENT = status.HTTP_204_NO_CONTENT


@router.get("/listings", response_model=AdminListingPage, summary="房源列表（全状态）")
def list_listings(
    db: DbDep,
    keyword: str | None = None,
    status: str | None = None,
    limit: int = Query(default=20, ge=1),
    cursor: str | None = None,
) -> AdminListingPage:
    return admin_service.list_listings(
        db, keyword=keyword, status=status, limit=limit, cursor=cursor
    )


@router.post("/listings/{listing_id}/offline", status_code=_NO_CONTENT, summary="强制下架")
def offline_listing(
    db: DbDep,
    operator: AdminUser,
    listing_id: int,
    payload: AdminOfflineReq,
) -> Response:
    admin_service.offline_listing(db, listing_id, payload.reason, int(operator.id))
    return Response(status_code=_NO_CONTENT)


@router.get("/users", response_model=AdminUserPage, summary="用户列表（不含管理员）")
def list_users(
    db: DbDep,
    keyword: str | None = None,
    role: str | None = None,
    status: str | None = None,
    limit: int = Query(default=20, ge=1),
    cursor: str | None = None,
) -> AdminUserPage:
    return admin_service.list_users(
        db, keyword=keyword, role=role, status=status, limit=limit, cursor=cursor
    )


@router.post("/users/{user_id}/disable", status_code=_NO_CONTENT, summary="禁用账号")
def disable_user(db: DbDep, operator: AdminUser, user_id: int) -> Response:
    admin_service.disable_user(db, user_id, int(operator.id))
    return Response(status_code=_NO_CONTENT)


@router.post("/users/{user_id}/enable", status_code=_NO_CONTENT, summary="启用账号")
def enable_user(db: DbDep, operator: AdminUser, user_id: int) -> Response:
    admin_service.enable_user(db, user_id, int(operator.id))
    return Response(status_code=_NO_CONTENT)
