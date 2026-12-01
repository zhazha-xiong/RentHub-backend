"""安全相关：密码哈希、JWT 签发与校验。

- 密码用 argon2id。
- 令牌结构：sub（用户 id）、role、tv（token_version）、jti、typ（access/refresh）、exp、iat、iss。
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

_hasher = PasswordHasher()

TokenType = Literal["access", "refresh"]


def hash_password(raw: str) -> str:
    return _hasher.hash(raw)


def verify_password(raw: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, raw)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(hashed: str) -> bool:
    try:
        return _hasher.check_needs_rehash(hashed)
    except InvalidHashError:
        return True


@dataclass(frozen=True)
class TokenPayload:
    sub: int
    role: str
    tv: int
    jti: str
    typ: TokenType
    exp: datetime


def _encode(sub: int, role: str, tv: int, typ: TokenType, ttl: int) -> tuple[str, str, datetime]:
    now = datetime.now(UTC)
    exp = now + timedelta(seconds=ttl)
    jti = uuid.uuid4().hex
    payload: dict[str, Any] = {
        "sub": str(sub),
        "role": role,
        "tv": tv,
        "typ": typ,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "iss": settings.JWT_ISSUER,
    }
    token = jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256")
    return token, jti, exp


def create_access_token(user_id: int, role: str, token_version: int) -> tuple[str, str, datetime]:
    return _encode(user_id, role, token_version, "access", settings.JWT_ACCESS_TTL)


def create_refresh_token(
    user_id: int, role: str, token_version: int, remember: bool = False
) -> tuple[str, str, datetime]:
    ttl = settings.JWT_REFRESH_TTL_REMEMBER if remember else settings.JWT_REFRESH_TTL
    return _encode(user_id, role, token_version, "refresh", ttl)


def create_token_pair(
    user_id: int, role: str, token_version: int, remember: bool = False
) -> tuple[str, str, str, datetime]:
    """返回 (access_token, refresh_token, refresh_jti, refresh_exp)。"""
    access, _, _ = create_access_token(user_id, role, token_version)
    refresh, refresh_jti, refresh_exp = create_refresh_token(
        user_id, role, token_version, remember=remember
    )
    return access, refresh, refresh_jti, refresh_exp


def decode_token(token: str, *, expected: TokenType) -> TokenPayload:
    try:
        raw = jwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=["HS256"],
            issuer=settings.JWT_ISSUER,
            options={"require": ["exp", "sub", "jti", "typ"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AppError(ErrorCode.AUTH_REQUIRED, "令牌已过期") from exc
    except jwt.InvalidTokenError as exc:
        raise AppError(ErrorCode.AUTH_REQUIRED, "令牌无效") from exc

    if raw.get("typ") != expected:
        raise AppError(ErrorCode.AUTH_REQUIRED, "令牌类型不符")
    try:
        return TokenPayload(
            sub=int(raw["sub"]),
            role=str(raw["role"]),
            tv=int(raw.get("tv", 0)),
            jti=str(raw["jti"]),
            typ=expected,
            exp=datetime.fromtimestamp(int(raw["exp"]), tz=UTC),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise AppError(ErrorCode.AUTH_REQUIRED, "令牌无效") from exc


def random_nickname() -> str:
    """注册时未填昵称的随机名字，长度落在 2–16 字之间。

    `users.nickname` 为 varchar(16)，接口侧校验 2–16 字；
    这里生成「形容词 + 名词 + 2 位数字」，最长 3 + 3 + 2 = 8 字，稳在限内。
    """
    adjectives = ["静", "暖", "明亮", "灵巧", "温和", "轻快"]
    nouns = ["水獭", "枫叶", "熊猫", "港湾", "雪松", "云雀"]
    return f"{secrets.choice(adjectives)}{secrets.choice(nouns)}{secrets.randbelow(90) + 10}"


def signature_for_token(jti: str) -> str:
    """把令牌的 jti 归一到黑名单/幂等键用的字符串。"""
    return f"jti:{jti}"
