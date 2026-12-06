"""用户数据访问。默认过滤软删除，业务判断不写在这里。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.models.user import User


def get_by_id(db: Session, user_id: int, *, include_deleted: bool = False) -> User | None:
    stmt = select(User).where(User.id == user_id)
    if not include_deleted:
        stmt = stmt.where(User.deleted_at.is_(None))
    return db.execute(stmt).scalar_one_or_none()


def get_by_ids(
    db: Session, user_ids: list[int], *, include_deleted: bool = True
) -> dict[int, User]:
    if not user_ids:
        return {}
    stmt = select(User).where(User.id.in_(set(user_ids)))
    if not include_deleted:
        stmt = stmt.where(User.deleted_at.is_(None))
    rows = db.execute(stmt).scalars()
    return {row.id: row for row in rows}


def list_users(
    db: Session,
    *,
    keyword: str | None = None,
    role: str | None = None,
    status: str | None = None,
    limit: int = 20,
    before: tuple[datetime, int] | None = None,
) -> list[User]:
    stmt = select(User).where(User.deleted_at.is_(None), User.role != "admin")
    if role:
        stmt = stmt.where(User.role == role)
    if status:
        stmt = stmt.where(User.status == status)
    if keyword:
        pattern = f"%{keyword}%"
        stmt = stmt.where(
            or_(User.account.ilike(pattern), User.nickname.ilike(pattern))
        )
    if before is not None:
        created_at, last_id = before
        stmt = stmt.where(
            (User.created_at < created_at)
            | ((User.created_at == created_at) & (User.id < last_id))
        )
    stmt = stmt.order_by(User.created_at.desc(), User.id.desc()).limit(limit + 1)
    return list(db.execute(stmt).scalars())


def get_by_account(db: Session, account: str) -> User | None:
    stmt = select(User).where(User.account == account, User.deleted_at.is_(None))
    return db.execute(stmt).scalar_one_or_none()


def account_exists(db: Session, account: str) -> bool:
    stmt = select(User.id).where(User.account == account, User.deleted_at.is_(None)).limit(1)
    return db.execute(stmt).scalar_one_or_none() is not None


def create(
    db: Session,
    *,
    account: str,
    password_hash: str,
    role: str,
    nickname: str,
    phone: str | None = None,
) -> User:
    user = User(
        account=account,
        password_hash=password_hash,
        role=role,
        nickname=nickname,
        phone=phone,
    )
    db.add(user)
    db.flush()
    return user


def touch_login(db: Session, user: User, when: datetime | None = None) -> None:
    user.last_login_at = when or datetime.now(UTC)


def bump_token_version(db: Session, user_id: int) -> None:
    db.execute(
        update(User)
        .where(User.id == user_id)
        .values(token_version=User.token_version + 1, updated_at=datetime.now(UTC))
    )


def set_status(db: Session, user_id: int, status: str) -> None:
    db.execute(
        update(User)
        .where(User.id == user_id)
        .values(status=status, updated_at=datetime.now(UTC))
    )


def update_profile(db: Session, user: User, **fields: object) -> User:
    for key, value in fields.items():
        setattr(user, key, value)
    user.updated_at = datetime.now(UTC)
    db.flush()
    return user


__all__ = [
    "account_exists",
    "bump_token_version",
    "create",
    "get_by_account",
    "get_by_id",
    "get_by_ids",
    "list_users",
    "set_status",
    "touch_login",
    "update_profile",
]
