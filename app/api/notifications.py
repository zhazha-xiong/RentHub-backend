"""通知路由（02 第 3.7 节）。只做参数校验与编排。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response, status

from app.core.deps import CurrentUser, DbDep
from app.schemas.notification import NotificationPage
from app.services import notification_service

router = APIRouter(prefix="/notifications", tags=["notifications"])

_NO_CONTENT = status.HTTP_204_NO_CONTENT


@router.get("", response_model=NotificationPage, summary="通知列表（时间倒序）")
def list_notifications(
    db: DbDep,
    user: CurrentUser,
    is_read: bool | None = None,
    limit: int = Query(default=20, ge=1),
    cursor: str | None = None,
) -> NotificationPage:
    return notification_service.list_notifications(
        db,
        int(user.id),  # type: ignore[attr-defined]
        is_read=is_read,
        limit=limit,
        cursor=cursor,
    )


@router.post("/{notification_id}/read", status_code=_NO_CONTENT, summary="标记单条已读")
def mark_read(db: DbDep, user: CurrentUser, notification_id: int) -> Response:
    notification_service.mark_read(
        db, notification_id, int(user.id)  # type: ignore[attr-defined]
    )
    return Response(status_code=_NO_CONTENT)


@router.post("/read-all", status_code=_NO_CONTENT, summary="全部已读")
def mark_all_read(db: DbDep, user: CurrentUser) -> Response:
    notification_service.mark_all_read(db, int(user.id))  # type: ignore[attr-defined]
    return Response(status_code=_NO_CONTENT)
