"""认证与账号的出入参（02 第 3.1 节）。

字段名、长度、枚举一律照契约写，不在路由里再各自校验。
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Role = Literal["tenant", "merchant", "admin"]
RegisterRole = Literal["tenant", "merchant"]
QualificationStatus = Literal["not_submitted", "pending", "approved", "rejected"]

_ACCOUNT_RE = re.compile(r"^[A-Za-z0-9]{4,20}$")
_PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
_HAS_LETTER = re.compile(r"[A-Za-z]")
_HAS_DIGIT = re.compile(r"\d")


class _StrictModel(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


def _validate_password(value: str) -> str:
    if not 8 <= len(value) <= 20:
        raise ValueError("密码需为 8-20 位")
    if not _HAS_LETTER.search(value) or not _HAS_DIGIT.search(value):
        raise ValueError("密码必须同时包含字母与数字")
    return value


class RegisterReq(_StrictModel):
    account: str = Field(min_length=4, max_length=20)
    password: str = Field(min_length=8, max_length=20)
    role: RegisterRole
    nickname: str | None = Field(default=None, min_length=2, max_length=16)

    @field_validator("account")
    @classmethod
    def _account_pattern(cls, value: str) -> str:
        if not _ACCOUNT_RE.match(value):
            raise ValueError("账号需为 4-20 位字母或数字")
        return value

    @field_validator("password")
    @classmethod
    def _password_rule(cls, value: str) -> str:
        return _validate_password(value)


class RegisterResp(_StrictModel):
    id: int
    account: str
    role: RegisterRole
    nickname: str


class LoginReq(_StrictModel):
    account: str = Field(min_length=1, max_length=20)
    password: str = Field(min_length=1, max_length=64)
    role: Role
    remember: bool = False


class UserBrief(_StrictModel):
    id: int
    account: str
    role: Role
    nickname: str
    phone: str | None = None
    status: Literal["active", "disabled"]
    qualification_status: QualificationStatus | None = None


class LoginResp(_StrictModel):
    access_token: str
    refresh_token: str
    expires_in: int
    user: UserBrief


class RefreshReq(_StrictModel):
    refresh_token: str = Field(min_length=1)


class RefreshResp(_StrictModel):
    access_token: str
    refresh_token: str
    expires_in: int


class ProfileUpdateReq(_StrictModel):
    nickname: str | None = Field(default=None, min_length=2, max_length=16)
    phone: str | None = Field(default=None, max_length=20)
    avatar_object_key: str | None = Field(default=None, max_length=255)

    @field_validator("nickname")
    @classmethod
    def _nickname_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value:
            raise ValueError("昵称不能为空")
        return value

    @field_validator("phone")
    @classmethod
    def _phone_pattern(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _PHONE_RE.match(value):
            raise ValueError("手机号格式不正确")
        return value


class ChangePasswordReq(_StrictModel):
    old_password: str = Field(min_length=1, max_length=64)
    new_password: str = Field(min_length=8, max_length=20)

    @field_validator("new_password")
    @classmethod
    def _new_password_rule(cls, value: str) -> str:
        return _validate_password(value)


class LogoutReq(_StrictModel):
    """登出可选带 refresh_token，把它一并作废。"""

    refresh_token: str | None = None
