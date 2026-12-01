"""资质与审核路由（02 第 3.5 节）。只做参数校验与编排。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status

from app.core.deps import AdminUser, DbDep, MerchantUser, require_role
from app.schemas.qualification import (
    AdminQualificationPage,
    QualificationReq,
    QualificationResp,
    QualifyRejectReq,
)
from app.services import qualification_service

merchant_router = APIRouter(
    prefix="/merchant",
    tags=["qualification"],
    dependencies=[Depends(require_role("merchant"))],
)

admin_qual_router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_role("admin"))],
)


@merchant_router.get(
    "/qualification", response_model=QualificationResp, summary="查我的资质"
)
def get_own(db: DbDep, user: MerchantUser) -> QualificationResp:
    return qualification_service.get_for_merchant(db, int(user.id))


@merchant_router.post(
    "/qualification",
    response_model=QualificationResp,
    status_code=status.HTTP_201_CREATED,
    summary="提交 / 重新提交资质",
)
def submit(db: DbDep, user: MerchantUser, payload: QualificationReq) -> QualificationResp:
    return qualification_service.submit(db, int(user.id), payload)


@admin_qual_router.get(
    "/qualifications",
    response_model=AdminQualificationPage,
    summary="资质列表（按状态过滤）",
)
def list_qualifications(
    db: DbDep,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1),
    cursor: str | None = None,
) -> AdminQualificationPage:
    return qualification_service.list_for_admin(
        db, status=status_filter, limit=limit, cursor=cursor
    )


@admin_qual_router.post(
    "/qualifications/{qualification_id}/approve",
    response_model=QualificationResp,
    summary="审核通过",
)
def approve(db: DbDep, operator: AdminUser, qualification_id: int) -> QualificationResp:
    return qualification_service.approve(db, qualification_id, int(operator.id))


@admin_qual_router.post(
    "/qualifications/{qualification_id}/reject",
    response_model=QualificationResp,
    summary="审核驳回",
)
def reject(
    db: DbDep,
    operator: AdminUser,
    qualification_id: int,
    payload: QualifyRejectReq,
) -> QualificationResp:
    return qualification_service.reject(
        db, qualification_id, int(operator.id), payload.reason
    )
