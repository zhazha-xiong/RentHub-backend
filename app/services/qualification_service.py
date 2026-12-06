"""资质业务规则与事务边界（02 第 3.5 节、第 4.3 节状态机）。

状态机：
- `not_submitted → pending`（提交）
- `rejected → pending`（重新提交）
- `approved → pending`（重新提交，在架房源不受影响）
- `pending → approved` / `pending → rejected`（管理员审核）

只有 `approved` 允许创建房源与上架，这正是房源模块调用的闸门。
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.storage import private_url
from app.repositories import qualification_repo, user_repo
from app.schemas.auth import QualificationStatus
from app.schemas.qualification import (
    AdminQualificationItem,
    AdminQualificationPage,
    QualificationFileOut,
    QualificationReq,
    QualificationResp,
    QualificationReviewOut,
)
from app.services import notification_hook

#: 允许提交（或重新提交）的当前状态；approved 也可重新提交，但在架房源不受影响
_SUBMITTABLE = ("not_submitted", "rejected", "approved")

#: 驳回原因最少字数
REJECT_REASON_MIN = 10


# ------------------------------------------------------------------ 查询


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _file_out(object_key: str, owner_id: int, file_id: int) -> QualificationFileOut:
    return QualificationFileOut(
        id=file_id, url=private_url(object_key, owner_id) or ""
    )


def _files_out(db: Session, qualification_id: int, owner_id: int) -> list[QualificationFileOut]:
    return [
        _file_out(item.object_key, owner_id, item.id)
        for item in qualification_repo.files_of(db, qualification_id)
    ]


def _reviews_out(db: Session, qualification_id: int) -> list[QualificationReviewOut]:
    return [
        QualificationReviewOut(
            action=item.action,
            reason=item.reason,
            created_at=_iso(item.created_at) or "",
        )
        for item in qualification_repo.reviews_of(db, qualification_id)
    ]


def _empty_resp(user_id: int) -> QualificationResp:
    """从未提交的商家：返回空壳，前端渲染「去提交」。"""
    return QualificationResp(
        id=0,
        status="not_submitted",
        legal_name="",
        shop_name=None,
        files=[],
        submitted_at=None,
        reviewed_at=None,
        reject_reason=None,
        reviews=[],
    )


def get_for_merchant(db: Session, user_id: int) -> QualificationResp:
    record = qualification_repo.get_by_user(db, user_id)
    if record is None:
        return _empty_resp(user_id)
    return QualificationResp(
        id=record.id,
        status=record.status,
        legal_name=record.legal_name,
        shop_name=record.shop_name,
        files=_files_out(db, record.id, user_id),
        submitted_at=_iso(record.submitted_at),
        reviewed_at=_iso(record.reviewed_at),
        reject_reason=record.reject_reason,
        reviews=_reviews_out(db, record.id),
    )


# ------------------------------------------------------------------ 提交


def submit(db: Session, user_id: int, payload: QualificationReq) -> QualificationResp:
    record = qualification_repo.get_by_user(db, user_id)
    if record is None:
        record = qualification_repo.create(
            db,
            user_id=user_id,
            legal_name=payload.legal_name,
            status="pending",
            shop_name=payload.shop_name,
            contact_phone=payload.contact_phone,
            shop_intro=payload.shop_intro,
        )
    else:
        if record.status not in _SUBMITTABLE:
            raise AppError(
                ErrorCode.QUAL_STATUS_INVALID,
                "当前资质状态不允许提交",
                {"status": record.status},
            )
        qualification_repo.update_fields(
            db,
            record,
            legal_name=payload.legal_name,
            shop_name=payload.shop_name,
            contact_phone=payload.contact_phone,
            shop_intro=payload.shop_intro,
            status="pending",
            submitted_at=datetime.now(UTC),
            # 重新提交时清掉上一轮驳回痕迹，审核人留空等新审
            reject_reason=None,
            reviewer_id=None,
            reviewed_at=None,
        )

    qualification_repo.replace_files(
        db,
        record.id,
        [
            {
                "object_key": item.object_key,
                "file_name": item.file_name,
                "file_type": item.file_type,
            }
            for item in payload.files
        ],
    )
    if record.submitted_at is None:
        qualification_repo.update_fields(db, record, submitted_at=datetime.now(UTC))
    notification_hook.on_qualification_submitted(db, record)
    db.commit()
    db.refresh(record)
    return get_for_merchant(db, user_id)


# ------------------------------------------------------------------ 审核


def approve(db: Session, qualification_id: int, reviewer_id: int) -> QualificationResp:
    record = _load_pending(db, qualification_id)
    qualification_repo.update_fields(
        db,
        record,
        status="approved",
        reviewer_id=reviewer_id,
        reviewed_at=datetime.now(UTC),
        reject_reason=None,
    )
    qualification_repo.add_review(
        db, qualification_id=record.id, reviewer_id=reviewer_id, action="approve"
    )
    notification_hook.on_qualification_approved(db, record)
    db.commit()
    db.refresh(record)
    return get_for_merchant(db, record.user_id)


def reject(
    db: Session, qualification_id: int, reviewer_id: int, reason: str
) -> QualificationResp:
    record = _load_pending(db, qualification_id)
    cleaned = reason.strip()
    if len(cleaned) < REJECT_REASON_MIN:
        raise AppError(
            ErrorCode.QUAL_REJECT_REASON_REQUIRED,
            f"驳回原因不少于 {REJECT_REASON_MIN} 字",
            {"min_length": REJECT_REASON_MIN, "actual": len(cleaned)},
        )

    qualification_repo.update_fields(
        db,
        record,
        status="rejected",
        reviewer_id=reviewer_id,
        reviewed_at=datetime.now(UTC),
        reject_reason=cleaned,
    )
    qualification_repo.add_review(
        db,
        qualification_id=record.id,
        reviewer_id=reviewer_id,
        action="reject",
        reason=cleaned,
    )
    notification_hook.on_qualification_rejected(db, record, cleaned)
    db.commit()
    db.refresh(record)
    return get_for_merchant(db, record.user_id)


def _load_pending(db: Session, qualification_id: int):
    record = qualification_repo.get_by_id(db, qualification_id)
    if record is None:
        raise AppError(ErrorCode.NOT_FOUND, "资质记录不存在")
    if record.status != "pending":
        raise AppError(
            ErrorCode.QUAL_STATUS_INVALID,
            "只有待审核的资质可以审核",
            {"status": record.status},
        )
    return record


# ------------------------------------------------------------------ 管理员列表


def list_for_admin(
    db: Session,
    *,
    status: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> AdminQualificationPage:
    from app.services.search_service import SortKey

    before = None
    if cursor:
        key = SortKey.decode(cursor)
        before = (datetime.fromisoformat(str(key.primary)), key.id)

    limit = max(1, min(limit, 50))
    rows = qualification_repo.list_pending(db, status=status, limit=limit, before=before)

    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        tail = rows[-1]
        next_cursor = SortKey(
            primary=_iso(tail.submitted_at) or "1970-01-01T00:00:00+00:00", id=tail.id
        ).encode()

    users = user_repo.get_by_ids(db, [item.user_id for item in rows])
    return AdminQualificationPage(
        items=[
            AdminQualificationItem(
                id=item.id,
                user_id=item.user_id,
                merchant_name=(
                    users[item.user_id].nickname
                    if item.user_id in users
                    else (item.shop_name or item.legal_name)
                ),
                status=item.status,
                legal_name=item.legal_name,
                shop_name=item.shop_name,
                submitted_at=_iso(item.submitted_at),
                reviewed_at=_iso(item.reviewed_at),
                reject_reason=item.reject_reason,
                files=_files_out(db, item.id, item.user_id),
            )
            for item in rows
        ],
        next_cursor=next_cursor,
    )


# ------------------------------------------------------------------ 供其它模块调用的闸门


def status_for_user(db: Session, user_id: int) -> QualificationStatus:
    record = qualification_repo.get_by_user(db, user_id)
    if record is None:
        return "not_submitted"
    return record.status  # type: ignore[return-value]


def statuses_for_users(db: Session, user_ids: list[int]) -> dict[int, QualificationStatus]:
    mapping = qualification_repo.status_map(db, user_ids)
    return {int(key): value for key, value in mapping.items()}  # type: ignore[misc]


def ensure_approved(db: Session, user_id: int) -> None:
    """资质闸门：非 approved 一律 403 QUAL_NOT_APPROVED。

    房源新建与上架、商家接收订单都过这一关。
    """
    current = status_for_user(db, user_id)
    if current != "approved":
        raise AppError(
            ErrorCode.QUAL_NOT_APPROVED,
            "商家资质未通过，暂不能进行该操作",
            {"qualification_status": current},
        )
