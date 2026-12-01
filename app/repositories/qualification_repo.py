"""资质数据访问。软删除不适用（资质随账号走），业务判断不写在这里。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.qualification import (
    MerchantQualification,
    QualificationFile,
    QualificationReview,
)


def get_by_user(db: Session, user_id: int) -> MerchantQualification | None:
    return db.execute(
        select(MerchantQualification).where(MerchantQualification.user_id == user_id)
    ).scalar_one_or_none()


def get_by_id(db: Session, qualification_id: int) -> MerchantQualification | None:
    return db.execute(
        select(MerchantQualification).where(MerchantQualification.id == qualification_id)
    ).scalar_one_or_none()


def status_map(db: Session, user_ids: list[int]) -> dict[str, str]:
    """批量取状态，缺记录的商家视为 not_submitted。"""
    if not user_ids:
        return {}
    rows = db.execute(
        select(MerchantQualification.user_id, MerchantQualification.status).where(
            MerchantQualification.user_id.in_(user_ids)
        )
    ).all()
    mapping: dict[str, str] = {str(int(row[0])): str(row[1]) for row in rows}
    for user_id in user_ids:
        mapping.setdefault(str(int(user_id)), "not_submitted")
    return mapping


def create(
    db: Session,
    *,
    user_id: int,
    legal_name: str,
    status: str = "not_submitted",
    shop_name: str | None = None,
    contact_phone: str | None = None,
    shop_intro: str | None = None,
) -> MerchantQualification:
    record = MerchantQualification(
        user_id=user_id,
        legal_name=legal_name,
        status=status,
        shop_name=shop_name,
        contact_phone=contact_phone,
        shop_intro=shop_intro,
    )
    db.add(record)
    db.flush()
    return record


def update_fields(db: Session, record: MerchantQualification, **fields: object) -> None:
    for key, value in fields.items():
        setattr(record, key, value)
    record.updated_at = datetime.now(UTC)
    db.flush()


def replace_files(
    db: Session, qualification_id: int, files: list[dict[str, object]]
) -> None:
    """整体覆盖材料列表，按传入顺序置 sort。"""
    db.execute(
        QualificationFile.__table__.delete().where(
            QualificationFile.qualification_id == qualification_id
        )
    )
    for index, item in enumerate(files):
        db.add(
            QualificationFile(
                qualification_id=qualification_id,
                file_type=str(item.get("file_type") or "other"),
                object_key=str(item["object_key"]),
                file_name=str(item["file_name"]),
                sort=index,
            )
        )
    db.flush()


def files_of(db: Session, qualification_id: int) -> list[QualificationFile]:
    return list(
        db.execute(
            select(QualificationFile)
            .where(QualificationFile.qualification_id == qualification_id)
            .order_by(QualificationFile.sort, QualificationFile.id)
        ).scalars()
    )


def add_review(
    db: Session,
    *,
    qualification_id: int,
    reviewer_id: int,
    action: str,
    reason: str | None = None,
) -> QualificationReview:
    review = QualificationReview(
        qualification_id=qualification_id,
        reviewer_id=reviewer_id,
        action=action,
        reason=reason,
    )
    db.add(review)
    db.flush()
    return review


def reviews_of(db: Session, qualification_id: int) -> list[QualificationReview]:
    """按时间倒序（03 要求资质页按倒序展示审核记录）。"""
    return list(
        db.execute(
            select(QualificationReview)
            .where(QualificationReview.qualification_id == qualification_id)
            .order_by(QualificationReview.created_at.desc(), QualificationReview.id.desc())
        ).scalars()
    )


def list_pending(
    db: Session,
    *,
    status: str | None = None,
    limit: int = 20,
    before: tuple[datetime, int] | None = None,
) -> list[MerchantQualification]:
    stmt = select(MerchantQualification)
    if status:
        stmt = stmt.where(MerchantQualification.status == status)
    if before is not None:
        submitted_at, last_id = before
        stmt = stmt.where(
            (MerchantQualification.submitted_at < submitted_at)
            | (
                (MerchantQualification.submitted_at == submitted_at)
                & (MerchantQualification.id < last_id)
            )
        )
    stmt = stmt.order_by(
        MerchantQualification.submitted_at.desc().nulls_last(),
        MerchantQualification.id.desc(),
    ).limit(limit + 1)
    return list(db.execute(stmt).scalars())
