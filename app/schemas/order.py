"""订单与支付的出入参（02 第 3.4 节）。"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

OrderStatus = Literal["pending", "confirmed", "completed", "rejected", "cancelled"]


class _In(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class OrderCreateReq(_In):
    listing_id: int = Field(gt=0)
    months: int = Field(ge=1, le=24)
    check_in_date: date
    occupant_count: int | None = Field(default=None, ge=1, le=6)
    contact_phone: str | None = Field(default=None, max_length=20)
    remark: str | None = Field(default=None, max_length=200)

    @field_validator("check_in_date")
    @classmethod
    def _check_in_window(cls, value: date) -> date:
        from datetime import timedelta

        today = date.today()
        if value < today + timedelta(days=1):
            raise ValueError("入住日期不早于次日")
        if value > today + timedelta(days=90):
            raise ValueError("入住日期不晚于 90 天后")
        return value


class OrderRejectReq(_In):
    reason: str = Field(min_length=1, max_length=100)


class OrderCancelReq(_In):
    reason: str | None = Field(default=None, max_length=255)


class OrderOut(_Out):
    id: int
    order_no: str
    status: OrderStatus
    listing_id: int
    snapshot: dict[str, Any]
    rent: int
    months: int
    deposit: int
    service_fee: int
    total_amount: int
    check_in_date: str
    created_at: str


class OrderLogOut(_Out):
    from_status: OrderStatus | None
    to_status: OrderStatus
    operator_name: str
    reason: str | None
    created_at: str


class PaymentOut(_Out):
    id: int
    order_id: int
    type: Literal["pay", "refund"]
    amount: int
    trade_no: str
    created_at: str


class OrderDetail(OrderOut):
    listing_title: str
    cover: str | None
    logs: list[OrderLogOut]
    payments: list[PaymentOut]
    can_confirm: bool
    can_reject: bool
    can_complete: bool
    can_cancel: bool
    can_pay: bool = False


class OrderPage(_Out):
    items: list[OrderOut]
    next_cursor: str | None


class PaymentPage(_Out):
    items: list[PaymentOut]
    next_cursor: str | None
