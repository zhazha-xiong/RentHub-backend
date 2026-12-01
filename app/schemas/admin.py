"""管理员接口的出入参（02 第 3.8 节）。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

_LISTING_STATUS = (
    "draft",
    "online",
    "locked",
    "rented",
    "offline",
)


class _In(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class AdminListingItem(_Out):
    id: int
    title: str
    status: str
    merchant_id: int
    rent: int
    region_code: str
    updated_at: str


class AdminListingPage(_Out):
    items: list[AdminListingItem]
    next_cursor: str | None


class AdminOfflineReq(_In):
    reason: str = Field(min_length=1, max_length=255)


__all__ = [
    "_LISTING_STATUS",
    "AdminListingItem",
    "AdminListingPage",
    "AdminOfflineReq",
]
