"""通知的出入参（02 第 3.7 节）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class NotificationItem(_Out):
    id: int
    type: Literal["order", "listing", "system"]
    title: str
    body: str
    target_type: str | None
    target_id: int | None
    is_read: bool
    created_at: str


class NotificationPage(_Out):
    items: list[NotificationItem]
    next_cursor: str | None
    unread_count: int
