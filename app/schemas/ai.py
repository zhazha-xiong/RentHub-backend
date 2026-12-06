"""AI 服务的出入参（02 第 3.6 节）。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Scene = Literal["find_house", "merchant_copy"]
CopyField = Literal["title", "description"]


class _In(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ChatReq(_In):
    session_id: int | None = Field(default=None, gt=0)
    scene: Scene
    message: str = Field(min_length=1, max_length=500)
    listing_id: int | None = Field(default=None, gt=0)


class ChatMessageOut(_Out):
    id: int
    role: Literal["user", "assistant"]
    content: str
    payload: dict[str, Any]
    created_at: str


class ChatMessagesPage(_Out):
    items: list[ChatMessageOut]


class PriceReq(_In):
    listing_id: int | None = Field(default=None, gt=0)
    region_code: str | None = Field(default=None, max_length=16)
    rooms: int | None = Field(default=None, ge=1, le=20)
    area: Decimal | None = Field(default=None, gt=0, le=9999)
    rent_type: Literal["whole", "shared"] | None = None

    @model_validator(mode="after")
    def _one_of_two(self) -> PriceReq:
        if self.listing_id is not None:
            return self
        missing = [
            name
            for name, value in (
                ("region_code", self.region_code),
                ("rooms", self.rooms),
                ("area", self.area),
            )
            if value is None
        ]
        if missing:
            raise ValueError("要么传 listing_id，要么传 region_code + rooms + area")
        return self


class PriceRangeOut(_Out):
    min: int
    max: int
    median: int


class PeerOut(_Out):
    title: str
    area: float
    decoration: str
    rent: int


class PriceResp(_Out):
    range: PriceRangeOut
    sample_count: int
    effective_count: int = 0
    relaxed: bool
    relaxed_on: list[Literal["area_bucket", "rooms", "rent_type"]] = Field(default_factory=list)
    peers: list[PeerOut] = Field(default_factory=list)
    note: str


class CopyDraft(_In):
    """编辑中的表单。只取文案生成关心的字段，其余忽略。"""

    title: str | None = Field(default=None, max_length=60)
    description: str | None = Field(default=None, max_length=500)
    region_code: str | None = Field(default=None, max_length=16)
    community: str | None = Field(default=None, max_length=64)
    address: str | None = Field(default=None, max_length=128)
    metro_line: str | None = Field(default=None, max_length=16)
    walk_minutes: int | None = Field(default=None, ge=0, le=180)
    rooms: int | None = Field(default=None, ge=1, le=20)
    halls: int | None = Field(default=None, ge=0, le=10)
    baths: int | None = Field(default=None, ge=0, le=10)
    area: Decimal | None = Field(default=None, gt=0, le=9999)
    floor: int | None = None
    total_floor: int | None = None
    orientation: str | None = None
    decoration: str | None = None
    house_type: str | None = None
    rent_type: Literal["whole", "shared"] | None = None
    has_elevator: bool | None = None
    rent: int | None = Field(default=None, ge=0)
    deposit: int | None = Field(default=None, ge=0)
    parking: str | None = None

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")


class CopyReq(_In):
    listing_id: int | None = Field(default=None, gt=0)
    draft: CopyDraft | None = None
    field: CopyField

    @model_validator(mode="after")
    def _need_source(self) -> CopyReq:
        if self.listing_id is None and self.draft is None:
            raise ValueError("listing_id 与 draft 至少传一个")
        return self


class CopyCandidate(_Out):
    text: str
    valid: bool
    violations: list[str] = Field(default_factory=list)


class CopyResp(_Out):
    candidates: list[CopyCandidate]
