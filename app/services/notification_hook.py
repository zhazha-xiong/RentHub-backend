"""业务事件 → 站内通知的触发点。

业务侧只调这里的方法，具体文案与收件人集中在本文件，便于统一维护。
所有方法只写通知、不 commit——提交由调用方的 service 事务负责。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.services import notification_service


def _yuan(cents: int) -> int:
    return int(cents) // 100


def _order_label(order) -> str:
    return f"订单 {order.order_no}"


def on_order_created(db: Session, order) -> None:
    """下单：通知商家有新订单待处理。"""
    notification_service.notify(
        db,
        order.merchant_id,
        "order",
        "收到新订单",
        f"{_order_label(order)} 待接单，请及时处理。",
        ("order", order.id),
    )


def on_order_paid(db: Session, order) -> None:
    """支付成功：通知商家款项已到账。"""
    notification_service.notify(
        db,
        order.merchant_id,
        "order",
        "订单已支付",
        f"{_order_label(order)} 租客已付款 {_yuan(order.total_amount)} 元，可以接单了。",
        ("order", order.id),
    )


def on_order_confirmed(db: Session, order) -> None:
    """接单：通知租客。"""
    notification_service.notify(
        db,
        order.tenant_id,
        "order",
        "商家已接单",
        f"{_order_label(order)} 已确认，房源进入已出租状态。",
        ("order", order.id),
    )


def on_order_rejected(db: Session, order, reason: str) -> None:
    """拒单：通知租客，正文含拒绝原因。"""
    notification_service.notify(
        db,
        order.tenant_id,
        "order",
        "商家已拒绝订单",
        f"{_order_label(order)} 被拒绝，原因：{reason}",
        ("order", order.id),
    )


def on_order_cancelled(db: Session, order, reason: str | None) -> None:
    """取消：通知商家（含系统超时取消）。"""
    suffix = f"，原因：{reason}" if reason else ""
    notification_service.notify(
        db,
        order.merchant_id,
        "order",
        "订单已取消",
        f"{_order_label(order)} 已被取消{suffix}。",
        ("order", order.id),
    )


def on_order_completed(db: Session, order) -> None:
    notification_service.notify(
        db,
        order.tenant_id,
        "order",
        "订单已完成",
        f"{_order_label(order)} 已完成，感谢使用。",
        ("order", order.id),
    )


def on_refund_issued(db: Session, order, amount: int) -> None:
    """退款：通知租客。"""
    notification_service.notify(
        db,
        order.tenant_id,
        "order",
        "退款已发起",
        f"{_order_label(order)} 退款 {_yuan(amount)} 元已发起，预计 1-3 个工作日到账。",
        ("order", order.id),
    )


def on_qualification_submitted(db: Session, qualification) -> None:
    notification_service.notify(
        db,
        qualification.user_id,
        "system",
        "资质已提交",
        "你的商家资质已提交，请等待平台审核。",
        ("qualification", qualification.id),
    )


def on_qualification_approved(db: Session, qualification) -> None:
    notification_service.notify(
        db,
        qualification.user_id,
        "system",
        "资质审核通过",
        "商家资质已通过审核，现在可以发布房源了。",
        ("qualification", qualification.id),
    )


def on_qualification_rejected(db: Session, qualification, reason: str) -> None:
    notification_service.notify(
        db,
        qualification.user_id,
        "system",
        "资质审核未通过",
        f"资质审核未通过，原因：{reason}。请补充材料后重新提交。",
        ("qualification", qualification.id),
    )


def on_listing_forced_offline(db: Session, listing, reason: str) -> None:
    notification_service.notify(
        db,
        listing.merchant_id,
        "listing",
        "房源被强制下架",
        f"「{listing.title}」已被管理员下架，原因：{reason}",
        ("listing", listing.id),
    )


def on_user_disabled(db: Session, user, offline_count: int) -> None:
    notification_service.notify(
        db,
        user.id,
        "system",
        "账号已被停用",
        f"账号已被管理员停用，名下 {offline_count} 套在架房源已下架。",
    )


def on_user_enabled(db: Session, user) -> None:
    notification_service.notify(
        db,
        user.id,
        "system",
        "账号已恢复",
        "账号已恢复正常，重新登录即可使用。",
    )


__all__ = [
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
    "on_refund_issued",
    "on_user_disabled",
    "on_user_enabled",
]
