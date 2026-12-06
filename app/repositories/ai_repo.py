"""AI 会话、消息与价格统计的数据访问。"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.ai import AiMessage, AiSession, PriceStat


def create_session(db: Session, user_id: int, scene: str, context: dict[str, Any]) -> AiSession:
    session = AiSession(user_id=user_id, scene=scene, context=context)
    db.add(session)
    db.flush()
    return session


def get_session(db: Session, session_id: int) -> AiSession | None:
    return db.execute(select(AiSession).where(AiSession.id == session_id)).scalar_one_or_none()


def update_context(db: Session, session: AiSession, context: dict[str, Any]) -> None:
    session.context = context
    session.updated_at = datetime.now(UTC)
    db.flush()


def add_message(
    db: Session,
    *,
    session_id: int,
    role: str,
    content: str,
    payload: dict[str, Any] | None = None,
) -> AiMessage:
    message = AiMessage(
        session_id=session_id,
        role=role,
        content=content,
        payload=payload or {},
    )
    db.add(message)
    db.flush()
    return message


def messages_of(db: Session, session_id: int) -> list[AiMessage]:
    """按时间正序。"""
    return list(
        db.execute(
            select(AiMessage)
            .where(AiMessage.session_id == session_id)
            .order_by(AiMessage.created_at, AiMessage.id)
        ).scalars()
    )


# ------------------------------------------------------------------ 价格统计


def latest_stat(
    db: Session,
    *,
    region_code: str,
    rooms: int,
    area_bucket: str,
    rent_type: str,
) -> PriceStat | None:
    """取该分组最近一天的统计行。"""
    return db.execute(
        select(PriceStat)
        .where(
            PriceStat.region_code == region_code,
            PriceStat.rooms == rooms,
            PriceStat.area_bucket == area_bucket,
            PriceStat.rent_type == rent_type,
        )
        .order_by(PriceStat.stat_date.desc())
        .limit(1)
    ).scalar_one_or_none()


def latest_stats_ignoring(
    db: Session,
    *,
    region_code: str,
    rooms: int,
    rent_type: str,
    ignore_area: bool = False,
    ignore_rooms: bool = False,
    ignore_rent_type: bool = False,
) -> list[PriceStat]:
    """放宽口径时用：忽略面积段、室数或租赁类型，返回每个分组最近一天的行。"""
    stmt = select(PriceStat).where(PriceStat.region_code == region_code)
    if not ignore_rent_type:
        stmt = stmt.where(PriceStat.rent_type == rent_type)
    if not ignore_rooms:
        stmt = stmt.where(PriceStat.rooms == rooms)
    rows = list(db.execute(stmt.order_by(PriceStat.stat_date.desc())).scalars())

    # 每组只留最新一天
    latest: dict[tuple[int, str, str], PriceStat] = {}
    for row in rows:
        key = (row.rooms, row.area_bucket, row.rent_type)
        if key not in latest or row.stat_date > latest[key].stat_date:
            latest[key] = row
    return list(latest.values())


def upsert_stat(
    db: Session,
    *,
    region_code: str,
    rooms: int,
    area_bucket: str,
    rent_type: str,
    stat_date: date,
    sample_count: int,
    p25: int,
    p50: int,
    p75: int,
) -> PriceStat:
    """同一天同一分组覆盖同一行（唯一键五列）。"""
    existing = db.execute(
        select(PriceStat).where(
            PriceStat.region_code == region_code,
            PriceStat.rooms == rooms,
            PriceStat.area_bucket == area_bucket,
            PriceStat.rent_type == rent_type,
            PriceStat.stat_date == stat_date,
        )
    ).scalar_one_or_none()

    if existing is not None:
        existing.sample_count = sample_count
        existing.p25 = p25
        existing.p50 = p50
        existing.p75 = p75
        existing.computed_at = datetime.now(UTC)
        db.flush()
        return existing

    row = PriceStat(
        region_code=region_code,
        rooms=rooms,
        area_bucket=area_bucket,
        rent_type=rent_type,
        stat_date=stat_date,
        sample_count=sample_count,
        p25=p25,
        p50=p50,
        p75=p75,
    )
    db.add(row)
    db.flush()
    return row
