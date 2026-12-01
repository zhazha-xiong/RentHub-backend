"""认证与账号路由（02 第 3.1 节）。只做参数校验与编排。"""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.core.deps import CurrentUser, DbDep, TokenPayloadDep
from app.schemas.auth import (
    ChangePasswordReq,
    LoginReq,
    LoginResp,
    LogoutReq,
    ProfileUpdateReq,
    RefreshReq,
    RefreshResp,
    RegisterReq,
    RegisterResp,
    UserBrief,
)
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])

_NO_CONTENT = status.HTTP_204_NO_CONTENT


@router.post(
    "/register",
    response_model=RegisterResp,
    status_code=status.HTTP_201_CREATED,
    summary="注册（仅租客与商家）",
)
def register(db: DbDep, payload: RegisterReq) -> RegisterResp:
    return auth_service.register(db, payload)


@router.post("/login", response_model=LoginResp, summary="登录（校验入口角色）")
def login(db: DbDep, payload: LoginReq) -> LoginResp:
    return auth_service.login(db, payload)


@router.post("/refresh", response_model=RefreshResp, summary="用 refresh_token 换新令牌")
def refresh(db: DbDep, payload: RefreshReq) -> RefreshResp:
    return auth_service.refresh(db, payload.refresh_token)


@router.get("/me", response_model=UserBrief, summary="当前账号")
def me(db: DbDep, user: CurrentUser) -> UserBrief:
    return auth_service.brief_of(db, user)


@router.post("/logout", status_code=_NO_CONTENT, summary="登出（令牌进黑名单）")
def logout(token: TokenPayloadDep, body: LogoutReq | None = None) -> Response:
    auth_service.logout(token.jti, token.exp, body.refresh_token if body else None)
    return Response(status_code=_NO_CONTENT)


@router.put("/password", status_code=_NO_CONTENT, summary="修改密码")
def change_password(db: DbDep, user: CurrentUser, payload: ChangePasswordReq) -> Response:
    auth_service.change_password(db, user, payload)
    return Response(status_code=_NO_CONTENT)


@users_router.patch("/me", response_model=UserBrief, summary="修改个人资料")
def patch_me(db: DbDep, user: CurrentUser, payload: ProfileUpdateReq) -> UserBrief:
    return auth_service.patch_profile(db, user, payload)
