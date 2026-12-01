"""鉴权依赖：current_user、require_role。

校验顺序固定：令牌存在 → 签名与类型 → 用户存在且未删除 → 未禁用 → token_version 一致。
任一步不通过都按 02 的错误码返回，不泄露账号是否存在。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.cache import exists as cache_exists
from app.core.db import get_db
from app.core.errors import AppError, ErrorCode
from app.core.responses import bind_user_id
from app.core.security import TokenPayload, decode_token, signature_for_token

_bearer = HTTPBearer(auto_error=False, description="Bearer <access_token>")


def get_token_payload(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> TokenPayload:
    if credentials is None or not credentials.credentials:
        raise AppError(ErrorCode.AUTH_REQUIRED, "请先登录")
    payload = decode_token(credentials.credentials, expected="access")
    if cache_exists(signature_for_token(payload.jti)):
        raise AppError(ErrorCode.AUTH_REQUIRED, "令牌已失效")
    request.state.token_payload = payload
    return payload


PayloadDep = Annotated[TokenPayload, Depends(get_token_payload)]
TokenPayloadDep = PayloadDep
DbDep = Annotated[Session, Depends(get_db)]


def current_user(payload: PayloadDep, db: DbDep):
    from app.repositories.user_repo import get_by_id  # 局部导入，避免 core 反向依赖

    user = get_by_id(db, payload.sub)
    if user is None:
        raise AppError(ErrorCode.AUTH_REQUIRED, "登录状态已失效")
    if user.status == "disabled":
        raise AppError(ErrorCode.AUTH_ACCOUNT_DISABLED, "账号已被停用")
    if user.token_version != payload.tv:
        raise AppError(ErrorCode.AUTH_REQUIRED, "令牌已失效，请重新登录")
    bind_user_id(user.id)
    return user


CurrentUser = Annotated[object, Depends(current_user)]


def optional_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    db: DbDep,
):
    """匿名可访问的接口用它：带有效令牌返回用户，不带或无效返回 None。

    令牌坏了不抛 401——列表与详情对匿名开放，坏令牌按匿名处理即可，
    否则一个过期令牌会让公开页面整页打不开。
    """
    if credentials is None or not credentials.credentials:
        return None
    try:
        payload = decode_token(credentials.credentials, expected="access")
    except AppError:
        return None
    if cache_exists(signature_for_token(payload.jti)):
        return None

    from app.repositories.user_repo import get_by_id

    user = get_by_id(db, payload.sub)
    if user is None or user.status == "disabled" or user.token_version != payload.tv:
        return None
    bind_user_id(user.id)
    return user


OptionalUser = Annotated[object | None, Depends(optional_user)]


def require_role(*roles: str) -> Callable[..., object]:
    """角色依赖工厂：角色不符统一 403 AUTH_FORBIDDEN。"""

    def _checker(user: CurrentUser) -> object:
        if user.role not in roles:  # type: ignore[attr-defined]
            raise AppError(ErrorCode.AUTH_FORBIDDEN, "无权访问该资源")
        return user

    return _checker


def require_merchant(user: CurrentUser) -> object:
    """商家专属依赖：非商家一律 403。"""
    if getattr(user, "role", None) != "merchant":
        raise AppError(ErrorCode.AUTH_FORBIDDEN, "该操作仅限商家")
    return user


#: 管理员依赖别名，路由签名里直接写 `operator: AdminUser`
AdminUser = Annotated[object, Depends(require_role("admin"))]
#: 商家依赖别名
MerchantUser = Annotated[object, Depends(require_merchant)]
