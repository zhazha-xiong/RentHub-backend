"""通知数据访问。"""

from __future__ import annotations

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.notification import Notification


def add(
    db: Session,
    *,
    user_id: int,
    type_: str,
    title: str,
    body: str,
    target_type: str | None = None,
    target_id: int | None = None,
) -> Notification:
    row = Notification(
        user_id=user_id,
        type=type_,
        title=title[:64],
        body=body[:255],
        target_type=target_type,
        target_id=target_id,
    )
    db.add(row)
    db.flush()
    return row


def get(db: Session, notification_id: int) -> Notification | None:
    return db.execute(
        select(Notification).where(Notification.id == notification_id)
    ).scalar_one_or_none()


def list_page(
    db: Session,
    *,
    user_id: int,
    is_read: bool | None = None,
    limit: int = 20,
    before: tuple[object, int] | None = None,
) -> list[Notification]:
    stmt = select(Notification).where(Notification.user_id == user_id)
    if is_read is not None:
        stmt = stmt.where(Notification.is_read.is_(is_read))
    if before is not None:
        created_at, last_id = before
        stmt = stmt.where(
            (Notification.created_at < created_at)
            | ((Notification.created_at == created_at) & (Notification.id < last_id))
        )
    stmt = stmt.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(
        limit + 1
    )
    return list(db.execute(stmt).scalars())


def unread_count(db: Session, user_id: int) -> int:
    return int(
        db.execute(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user_id, Notification.is_read.is_(False))
        ).scalar_one()
    )


def mark_read(db: Session, notification_id: int) -> None:
    db.execute(
        update(Notification)
        .where(Notification.id == notification_id)
        .values(is_read=True)
    )


def mark_all_read(db: Session, user_id: int) -> int:
    result = db.execute(
        update(Notification)
        .where(Notification.user_id == user_id, Notification.is_read.is_(False))
        .values(is_read=True)
    )
    return int(result.rowcount or 0)
