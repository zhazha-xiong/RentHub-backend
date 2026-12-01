"""通知触发器（M6 接真前留空实现）。

业务侧只调用这里的方法，M6 落地时替换成本文件的真实实现，业务代码不动。
"""

from __future__ import annotations

from sqlalchemy.orm import Session


def _noop(*args: object, **kwargs: object) -> None:
    return None


def on_order_created(db: Session, order) -> None:
    return None


def on_order_paid(db: Session, order) -> None:
    return None


def on_order_confirmed(db: Session, order) -> None:
    return None


def on_order_rejected(db: Session, order, reason: str) -> None:
    return None


def on_order_cancelled(db: Session, order, reason: str | None) -> None:
    return None


def on_order_completed(db: Session, order) -> None:
    return None


def on_user_disabled(db: Session, user, offline_count: int) -> None:
    return None


def on_user_enabled(db: Session, user) -> None:
    return None


def on_listing_forced_offline(db: Session, listing, reason: str) -> None:
    return None


def on_qualification_submitted(db: Session, qualification) -> None:
    return None


def on_qualification_approved(db: Session, qualification) -> None:
    return None


def on_qualification_rejected(db: Session, qualification, reason: str) -> None:
    return None


__all__ = [
    "_noop",
    "on_listing_forced_offline",
    "on_order_cancelled",
    "on_order_completed",
    "on_order_confirmed",
    "on_order_created",
    "on_order_paid",
    "on_order_rejected",
    "on_qualification_approved",
    "on_qualification_rejected",
    "on_qualification_submitted",
    "on_user_disabled",
    "on_user_enabled",
]
