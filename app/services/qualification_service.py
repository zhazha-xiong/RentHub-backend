"""资质状态查询（M4 接真前的最小实现）。

`brief_of` 需要给商家返回 `qualification_status`，搜索结果要算商家可信分；
M4 之前资质表还不存在，统一返回 `not_submitted`。M4 落地时只改本文件。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.schemas.auth import QualificationStatus


def status_for_user(db: Session, user_id: int) -> QualificationStatus:
    return "not_submitted"


def statuses_for_users(db: Session, user_ids: list[int]) -> dict[int, QualificationStatus]:
    return {user_id: "not_submitted" for user_id in user_ids}


def ensure_approved(db: Session, user_id: int) -> None:
    """房源侧的资质闸门。M4 接真后换成真实校验。"""
    return None
