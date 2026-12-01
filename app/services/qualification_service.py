"""资质状态查询（M4 接真前的最小实现）。

`brief_of` 需要给商家返回 `qualification_status`，M4 之前资质表还不存在，
这里统一返回 `not_submitted`；M4 落地时只替换本文件，不动 auth_service。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.schemas.auth import QualificationStatus


def status_for_user(db: Session, user_id: int) -> QualificationStatus:
    return "not_submitted"
