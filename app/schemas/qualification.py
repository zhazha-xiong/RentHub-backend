"""资质与审核的出入参（02 第 3.5 节）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

QualificationStatus = Literal["not_submitted", "pending", "approved", "rejected"]


class _In(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class QualificationFileIn(_In):
    object_key: str = Field(min_length=1, max_length=255)
    file_name: str = Field(min_length=1, max_length=128)
    file_type: Literal["business_license", "legal_id", "other"] = "other"


class QualificationReq(_In):
    legal_name: str = Field(min_length=1, max_length=64)
    shop_name: str | None = Field(default=None, max_length=20)
    contact_phone: str | None = Field(default=None, max_length=20)
    shop_intro: str | None = Field(default=None, max_length=200)
    files: list[QualificationFileIn] = Field(default_factory=list)

    @field_validator("files")
    @classmethod
    def _at_least_one(cls, value: list[QualificationFileIn]) -> list[QualificationFileIn]:
        if not value:
            raise ValueError("资质材料至少 1 张")
        if len(value) > 5:
            raise ValueError("资质材料最多 5 张")
        return value


class QualificationFileOut(_Out):
    id: int
    url: str


class QualificationReviewOut(_Out):
    action: Literal["approve", "reject"]
    reason: str | None
    created_at: str


class QualificationResp(_Out):
    id: int
    status: QualificationStatus
    legal_name: str
    shop_name: str | None
    files: list[QualificationFileOut]
    submitted_at: str | None
    reviewed_at: str | None
    reject_reason: str | None
    reviews: list[QualificationReviewOut]


class QualifyRejectReq(_In):
    reason: str = Field(min_length=1, max_length=255)


class AdminQualificationItem(_Out):
    id: int
    user_id: int
    merchant_name: str = ""
    status: QualificationStatus
    legal_name: str
    shop_name: str | None
    submitted_at: str | None
    reviewed_at: str | None = None
    reject_reason: str | None = None
    files: list[QualificationFileOut]


class AdminQualificationPage(_Out):
    items: list[AdminQualificationItem]
    next_cursor: str | None
