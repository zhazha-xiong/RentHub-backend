"""管理员处置：房源下架、账号禁用与启用（02 第 3.8 节）。

权限边界：
- 全部接口只允许 admin；
- 目标账号是 admin 时一律拒绝（`AUTH_FORBIDDEN`），避免管理员互相禁用造成锁死；
- 目标资源不存在返回 `NOT_FOUND` 404。
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.repositories import listing_repo, user_repo
from app.schemas.admin import AdminListingItem, AdminListingPage
from app.services import notification_hook
from app.services.search_service import SortKey


def _load_target_user(db: Session, user_id: int):
    user = user_repo.get_by_id(db, user_id)
    if user is None:
        raise AppError(ErrorCode.NOT_FOUND, "账号不存在")
    return user


def disable_user(db: Session, user_id: int, operator_id: int) -> None:
    user = _load_target_user(db, user_id)
    if user.role == "admin":
        raise AppError(ErrorCode.AUTH_FORBIDDEN, "不能禁用管理员账号")
    if user.status == "disabled":
        # 幂等：已禁用不报错，也不再重复加版本号
        return

    user_repo.set_status(db, user.id, "disabled")
    user_repo.bump_token_version(db, user.id)
    # 令牌立即失效之外，名下在线房源一并下架
    offline = listing_repo.offline_all_online(db, user.id)
    notification_hook.on_user_disabled(db, user, offline)
    db.commit()


def enable_user(db: Session, user_id: int, operator_id: int) -> None:
    user = _load_target_user(db, user_id)
    if user.role == "admin":
        raise AppError(ErrorCode.AUTH_FORBIDDEN, "不能操作管理员账号")
    if user.status == "active":
        return
    # 启用只恢复状态，不自动上架此前被下架的房源
    user_repo.set_status(db, user.id, "active")
    db.commit()


def offline_listing(db: Session, listing_id: int, reason: str, operator_id: int) -> None:
    listing = listing_repo.get(db, listing_id)
    if listing is None:
        raise AppError(ErrorCode.LISTING_NOT_FOUND, "房源不存在")
    if listing.status != "online":
        raise AppError(
            ErrorCode.LISTING_STATUS_INVALID,
            "只有已上架房源可以强制下架",
            {"status": listing.status},
        )
    listing_repo.set_status(db, listing, "offline")
    notification_hook.on_listing_forced_offline(db, listing, reason)
    db.commit()


def list_listings(
    db: Session,
    *,
    keyword: str | None = None,
    status: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> AdminListingPage:
    """管理员房源列表：包含全部状态（含 draft/offline），不含已删除。"""
    from sqlalchemy import or_, select

    from app.models.listing import Listing

    stmt = select(Listing).where(Listing.deleted_at.is_(None))
    if status:
        stmt = stmt.where(Listing.status == status)
    if keyword:
        pattern = f"%{keyword}%"
        stmt = stmt.where(
            or_(Listing.title.ilike(pattern), Listing.community.ilike(pattern))
        )
    if cursor:
        key = SortKey.decode(cursor)
        stmt = stmt.where(
            (Listing.updated_at < key.primary)
            | ((Listing.updated_at == key.primary) & (Listing.id < key.id))
        )
    stmt = stmt.order_by(Listing.updated_at.desc(), Listing.id.desc()).limit(limit + 1)
    rows = list(db.execute(stmt).scalars())

    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        tail = rows[-1]
        next_cursor = SortKey(primary=tail.updated_at.isoformat(), id=tail.id).encode()

    return AdminListingPage(
        items=[
            AdminListingItem(
                id=item.id,
                title=item.title,
                status=item.status,
                merchant_id=item.merchant_id,
                rent=item.rent,
                region_code=item.region_code,
                updated_at=(
                    item.updated_at.isoformat()
                    if isinstance(item.updated_at, datetime)
                    else str(item.updated_at)
                ),
            )
            for item in rows
        ],
        next_cursor=next_cursor,
    )


def now_utc() -> datetime:
    return datetime.now(UTC)
