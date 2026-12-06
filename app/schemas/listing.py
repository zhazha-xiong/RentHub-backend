"""房源与检索的出入参（02 第 3.2、3.3 节）。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Sort = Literal["composite", "latest", "price_asc", "price_desc"]
ListingStatus = Literal["draft", "online", "locked", "rented", "offline"]
RentType = Literal["whole", "shared"]


class _In(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ 出参


class CodeName(_Out):
    code: str
    name: str


class RentBucketOut(_Out):
    min: int
    max: int | None


class FacilitiesOut(_Out):
    bed: list[CodeName]
    public: list[CodeName]


class FiltersResp(_Out):
    regions: list[CodeName]
    metro_lines: list[CodeName]
    house_types: list[CodeName]
    orientations: list[CodeName]
    rent_buckets: list[RentBucketOut]
    facilities: FacilitiesOut


class ListingCard(_Out):
    id: int
    title: str
    cover: str | None
    region_name: str
    community: str | None
    layout: str
    area: float
    floor_desc: str | None
    rent: int
    tags: list[str]
    orientation_name: str | None = None
    decoration_name: str | None = None
    published_at: str | None = None
    published_label: str | None = None


class MerchantBrief(_Out):
    id: int
    name: str
    listing_count: int
    verified: bool


class MetroOut(_Out):
    line: str
    walk_minutes: int


class ListingSpec(_Out):
    rooms: int
    halls: int
    baths: int
    floor: int | None
    total_floor: int | None
    orientation: str | None
    decoration: str | None
    house_type: str | None
    rent_type: RentType
    available_date: str
    min_lease_months: int


class ListingFacilities(_Out):
    bed: list[str]
    public: list[str]


class PriceOut(_Out):
    rent: int
    deposit: int
    service_fee: int


class ListingDetail(ListingCard):
    description: str | None
    address: str
    metro: MetroOut | None
    spec: ListingSpec
    facilities: ListingFacilities
    images: list[str]
    price: PriceOut
    merchant: MerchantBrief
    status: ListingStatus
    payment_method: str | None = None
    viewing_method: str | None = None
    parking: str | None = None


class ListingPageStats(_Out):
    total: int
    today_new: int


class ListingPage(_Out):
    items: list[ListingCard]
    next_cursor: str | None
    total: int = 0
    stats: ListingPageStats | None = None


class MerchantListingCard(ListingCard):
    status: ListingStatus
    view_count: int = 0
    favorite_count: int = 0


class MerchantListingPage(_Out):
    items: list[MerchantListingCard]
    next_cursor: str | None
    counts: dict[str, int] = Field(default_factory=dict)


# ------------------------------------------------------------------ 入参


class FacilitiesIn(_In):
    bed: list[str] = Field(default_factory=list)
    public: list[str] = Field(default_factory=list)

    @field_validator("bed", "public")
    @classmethod
    def _dedupe(cls, value: list[str]) -> list[str]:
        seen: list[str] = []
        for item in value:
            if item not in seen:
                seen.append(item)
        return seen


class ListingWriteReq(_In):
    title: str = Field(min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=500)
    region_code: str = Field(min_length=1, max_length=16)
    community: str | None = Field(default=None, max_length=64)
    address: str = Field(min_length=1, max_length=128)
    metro_line: str | None = Field(default=None, max_length=16)
    walk_minutes: int | None = Field(default=None, ge=0, le=180)
    rooms: int = Field(ge=1, le=20)
    halls: int | None = Field(default=0, ge=0, le=10)
    baths: int | None = Field(default=0, ge=0, le=10)
    area: Decimal = Field(gt=0, le=9999.9)
    floor: int | None = Field(default=None, ge=-10, le=200)
    total_floor: int | None = Field(default=None, ge=1, le=200)
    orientation: str | None = Field(default=None, max_length=16)
    decoration: str | None = Field(default=None, max_length=16)
    house_type: str | None = Field(default=None, max_length=16)
    rent_type: RentType
    has_elevator: bool = False
    facilities: FacilitiesIn | None = None
    rent: int = Field(ge=0)
    deposit: int = Field(ge=0)
    available_date: date
    min_lease_months: int | None = Field(default=6, ge=1, le=36)
    payment_method: str | None = Field(default=None, max_length=16)
    viewing_method: str | None = Field(default=None, max_length=16)
    parking: str | None = Field(default=None, max_length=64)
    images: list[str] | None = None

    @field_validator("region_code")
    @classmethod
    def _region_known(cls, value: str) -> str:
        from app.constants.dicts import REGION_NAME_BY_CODE

        if value not in REGION_NAME_BY_CODE:
            raise ValueError("区域编码不在字典内")
        return value

    @model_validator(mode="after")
    def _floor_pair(self) -> ListingWriteReq:
        if (
            self.floor is not None
            and self.total_floor is not None
            and self.floor > self.total_floor
        ):
            raise ValueError("所在楼层不能大于总楼层")
        return self


class ListingStatusReq(_In):
    status: Literal["online", "offline"]


class ListingPatchReq(_In):
    """局部更新：只提交要改的字段。字段约束与 ListingWriteReq 同名项一致。

    状态判定在 service 层先于字段格式校验，所以这里不做 region 之类的跨字段校验，
    只是在确实传了某字段时校验其格式。
    """

    title: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=500)
    region_code: str | None = Field(default=None, min_length=1, max_length=16)
    community: str | None = Field(default=None, max_length=64)
    address: str | None = Field(default=None, min_length=1, max_length=128)
    metro_line: str | None = Field(default=None, max_length=16)
    walk_minutes: int | None = Field(default=None, ge=0, le=180)
    rooms: int | None = Field(default=None, ge=1, le=20)
    halls: int | None = Field(default=None, ge=0, le=10)
    baths: int | None = Field(default=None, ge=0, le=10)
    area: Decimal | None = Field(default=None, gt=0, le=9999.9)
    floor: int | None = Field(default=None, ge=-10, le=200)
    total_floor: int | None = Field(default=None, ge=1, le=200)
    orientation: str | None = Field(default=None, max_length=16)
    decoration: str | None = Field(default=None, max_length=16)
    house_type: str | None = Field(default=None, max_length=16)
    rent_type: RentType | None = None
    has_elevator: bool | None = None
    facilities: FacilitiesIn | None = None
    rent: int | None = Field(default=None, ge=0)
    deposit: int | None = Field(default=None, ge=0)
    available_date: date | None = None
    min_lease_months: int | None = Field(default=None, ge=1, le=36)
    payment_method: str | None = Field(default=None, max_length=16)
    viewing_method: str | None = Field(default=None, max_length=16)
    parking: str | None = Field(default=None, max_length=64)
    images: list[str] | None = None
