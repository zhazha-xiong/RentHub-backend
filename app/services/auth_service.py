"""认证与账号的业务规则与事务边界（02 第 3.1 节）。

路由只做参数校验与编排；这里负责唯一性、锁定、令牌签发与失效、资料更新。
所有方法自己开事务（commit），调用方不提交。
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.cache import exists as cache_exists
from app.core.cache import set_with_ttl
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import (
    create_token_pair,
    decode_token,
    hash_password,
    needs_rehash,
    random_nickname,
    signature_for_token,
    verify_password,
)
from app.models.user import User
from app.repositories import user_repo
from app.schemas.auth import (
    ChangePasswordReq,
    LoginReq,
    LoginResp,
    ProfileUpdateReq,
    RefreshResp,
    RegisterReq,
    RegisterResp,
    UserBrief,
)
from app.services import login_guard

# ------------------------------------------------------------------ 出参拼装


def brief_of(db: Session, user: User) -> UserBrief:
    qualification_status = None
    if user.role == "merchant":
        # 资质表在 M4 落地；此处按“未提交”兜底，M4 接真后改这一处
        from app.services.qualification_service import status_for_user

        qualification_status = status_for_user(db, user.id)
    return UserBrief(
        id=user.id,
        account=user.account,
        role=user.role,  # type: ignore[arg-type]
        nickname=user.nickname,
        phone=user.phone,
        status=user.status,  # type: ignore[arg-type]
        qualification_status=qualification_status,
    )


# ------------------------------------------------------------------ 注册


def register(db: Session, payload: RegisterReq) -> RegisterResp:
    if user_repo.account_exists(db, payload.account):
        raise AppError(ErrorCode.AUTH_ACCOUNT_EXISTS, "该账号已被注册")

    nickname = payload.nickname or random_nickname()
    user = user_repo.create(
        db,
        account=payload.account,
        password_hash=hash_password(payload.password),
        role=payload.role,
        nickname=nickname,
    )
    try:
        db.commit()
    except IntegrityError as exc:  # 并发注册同一账号，唯一索引兜底
        db.rollback()
        raise AppError(ErrorCode.AUTH_ACCOUNT_EXISTS, "该账号已被注册") from exc

    return RegisterResp(id=user.id, account=user.account, role=payload.role, nickname=user.nickname)


# ------------------------------------------------------------------ 登录


def login(db: Session, payload: LoginReq) -> LoginResp:
    account = payload.account

    # 入口处判锁：已锁定则直接 423；next_attempt 口径下“攒满失败次数”的账号在这里锁住
    state = login_guard.precheck(account)
    if state.locked:
        raise AppError(
            ErrorCode.AUTH_LOCKED,
            "账号已锁定，请稍后再试",
            {"retry_after": state.remaining_seconds},
        )

    user = user_repo.get_by_account(db, account)
    if user is None or not verify_password(payload.password, user.password_hash):
        _, locked = login_guard.record_failure(account)
        if locked:
            raise AppError(
                ErrorCode.AUTH_LOCKED,
                "账号已锁定，请稍后再试",
                {"retry_after": settings.LOGIN_LOCK_SECONDS},
            )
        raise AppError(ErrorCode.AUTH_INVALID_CREDENTIAL, "账号或密码错误")

    # 密码正确后才判入口与状态，避免用错误密码探测角色
    if user.status == "disabled":
        raise AppError(ErrorCode.AUTH_ACCOUNT_DISABLED, "账号已被停用")
    if user.role != payload.role:
        raise AppError(ErrorCode.AUTH_ROLE_MISMATCH, "登录入口与账号角色不一致")

    login_guard.clear(account)

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)

    user_repo.touch_login(db, user)
    access, refresh, _, _ = create_token_pair(
        user.id, user.role, user.token_version, remember=payload.remember
    )
    db.commit()

    db.refresh(user)
    return LoginResp(
        access_token=access,
        refresh_token=refresh,
        expires_in=settings.JWT_ACCESS_TTL,
        user=brief_of(db, user),
    )


# ------------------------------------------------------------------ 刷新与登出


def refresh(db: Session, refresh_token: str) -> RefreshResp:
    payload = decode_token(refresh_token, expected="refresh")
    # refresh 也是一次性令牌：换发后旧 jti 进黑名单，重放直接拒绝
    if cache_exists(signature_for_token(payload.jti)):
        raise AppError(ErrorCode.AUTH_REQUIRED, "登录状态已失效，请重新登录")
    user = user_repo.get_by_id(db, payload.sub)
    if user is None:
        raise AppError(ErrorCode.AUTH_REQUIRED, "登录状态已失效")
    if user.status == "disabled":
        raise AppError(ErrorCode.AUTH_ACCOUNT_DISABLED, "账号已被停用")
    if user.token_version != payload.tv:
        raise AppError(ErrorCode.AUTH_REQUIRED, "登录状态已失效，请重新登录")

    access, new_refresh, _, _ = create_token_pair(user.id, user.role, user.token_version)
    # 旧 refresh 用完即废，避免同一条 refresh 反复换发
    _blacklist(payload.jti, payload.exp)
    return RefreshResp(
        access_token=access,
        refresh_token=new_refresh,
        expires_in=settings.JWT_ACCESS_TTL,
    )


def logout(access_jti: str, access_exp: datetime, refresh_token: str | None = None) -> None:
    _blacklist(access_jti, access_exp)
    if refresh_token:
        try:
            payload = decode_token(refresh_token, expected="refresh")
        except AppError:
            return
        _blacklist(payload.jti, payload.exp)


def _blacklist(jti: str, exp: datetime) -> None:
    ttl = int((exp - datetime.now(UTC)).total_seconds())
    if ttl > 0:
        set_with_ttl(signature_for_token(jti), "1", ttl)


# ------------------------------------------------------------------ 资料与密码


def patch_profile(db: Session, user: User, payload: ProfileUpdateReq) -> UserBrief:
    fields = payload.model_dump(exclude_unset=True, exclude_none=True)
    if not fields:
        return brief_of(db, user)
    user_repo.update_profile(db, user, **fields)
    db.commit()
    db.refresh(user)
    return brief_of(db, user)


def change_password(db: Session, user: User, payload: ChangePasswordReq) -> None:
    if not verify_password(payload.old_password, user.password_hash):
        raise AppError(ErrorCode.AUTH_INVALID_CREDENTIAL, "原密码不正确")
    user.password_hash = hash_password(payload.new_password)
    # 改密后该账号所有旧令牌立即失效，包括当前这台设备
    user.token_version += 1
    user.updated_at = datetime.now(UTC)
    db.commit()
