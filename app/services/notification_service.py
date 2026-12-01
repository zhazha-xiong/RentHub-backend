"""站内通知（02 第 3.7 节）。

业务侧只调 `notify()`，不直接碰表；通知类型固定为 order / listing / system 三类。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.repositories import notification_repo
from app.schemas.notification import NotificationItem, NotificationPage


def notify(
    db: Session,
    user_id: int,
    type_: str,
    title: str,
    body: str,
    target: tuple[str, int] | None = None,
) -> None:
    """写一条站内通知。`target` 形如 ("order", order_id)，用于前端跳转。"""
    target_type, target_id = (target if target else (None, None))
    notification_repo.add(
        db,
        user_id=user_id,
        type_=type_,
        title=title,
        body=body,
        target_type=target_type,
        target_id=target_id,
    )


def _iso(value: datetime | None) -> str:
    return value.isoformat() if value else ""


def _to_item(row: Any) -> NotificationItem:
    return NotificationItem(
        id=row.id,
        type=row.type,  # type: ignore[arg-type]
        title=row.title,
        body=row.body,
        target_type=row.target_type,
        target_id=row.target_id,
        is_read=row.is_read,
        created_at=_iso(row.created_at),
    )


def list_notifications(
    db: Session,
    user_id: int,
    *,
    is_read: bool | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> NotificationPage:
    from app.services.search_service import SortKey

    before = None
    if cursor:
        key = SortKey.decode(cursor)
        before = (datetime.fromisoformat(str(key.primary)), key.id)

    limit = max(1, min(limit, 50))
    rows = notification_repo.list_page(
        db, user_id=user_id, is_read=is_read, limit=limit, before=before
    )

    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        tail = rows[-1]
        next_cursor = SortKey(primary=_iso(tail.created_at), id=tail.id).encode()

    return NotificationPage(
        items=[_to_item(row) for row in rows],
        next_cursor=next_cursor,
        unread_count=notification_repo.unread_count(db, user_id),
    )


def mark_read(db: Session, notification_id: int, user_id: int) -> None:
    row = notification_repo.get(db, notification_id)
    if row is None or row.user_id != user_id:
        # 不属于本人与不存在统一 404，避免探测
        raise AppError(ErrorCode.NOT_FOUND, "通知不存在")
    if not row.is_read:
        notification_repo.mark_read(db, notification_id)
    db.commit()


def mark_all_read(db: Session, user_id: int) -> None:
    notification_repo.mark_all_read(db, user_id)
    db.commit()


def unread_count(db: Session, user_id: int) -> int:
    return notification_repo.unread_count(db, user_id)


def now_utc() -> datetime:
    return datetime.now(UTC)
