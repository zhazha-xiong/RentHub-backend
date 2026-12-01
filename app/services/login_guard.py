"""登录失败计数与锁定。

用 Redis 计数，窗口与阈值来自配置（`LOGIN_MAX_FAIL` / `LOGIN_LOCK_SECONDS`）。
键按账号维度算，不区分入口角色——同一账号换入口试密码也要计入。

锁定口径由 `LOGIN_LOCK_AFTER` 控制：
- `immediately`（默认，按 02 第 726 行）：第 `LOGIN_MAX_FAIL` 次错误当场锁定，该次即返回 423；
- `next_attempt`（按 01 第 188 行与 03 第 92 行）：前 `LOGIN_MAX_FAIL` 次都回 401，
  第 `LOGIN_MAX_FAIL + 1` 次起返回 423。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.core import cache
from app.core.config import settings

_FAIL_KEY = "login:fail:{account}"
_LOCK_KEY = "login:lock:{account}"

LockMode = Literal["immediately", "next_attempt"]


def _fail_key(account: str) -> str:
    return _FAIL_KEY.format(account=account)


def _lock_key(account: str) -> str:
    return _LOCK_KEY.format(account=account)


@dataclass(frozen=True)
class LockState:
    locked: bool
    remaining_seconds: int


def lock_state(account: str) -> LockState:
    remaining = cache.ttl(_lock_key(account))
    if remaining and remaining > 0:
        return LockState(locked=True, remaining_seconds=remaining)
    return LockState(locked=False, remaining_seconds=0)


def is_locked(account: str) -> bool:
    return cache.exists(_lock_key(account))


def _lock(account: str) -> None:
    cache.set_with_ttl(_lock_key(account), "1", settings.LOGIN_LOCK_SECONDS)
    cache.delete(_fail_key(account))


def record_failure(account: str) -> tuple[int, bool]:
    """记一次失败。返回 (当前失败次数, 本次是否已触发锁定)。

    `immediately` 模式下第 N 次即锁（N = LOGIN_MAX_FAIL）；
    `next_attempt` 模式下失败次数攒到 N 后**不**锁本次，只在下一次请求入口处锁住。
    """
    fails = cache.incr_with_ttl(_fail_key(account), settings.LOGIN_LOCK_SECONDS)
    if settings.LOGIN_LOCK_AFTER == "immediately":
        if fails >= settings.LOGIN_MAX_FAIL:
            _lock(account)
            return fails, True
        return fails, False

    # next_attempt：达到阈值先不锁，等第 N+1 次请求
    if fails > settings.LOGIN_MAX_FAIL:
        _lock(account)
        return fails, True
    return fails, False


def precheck(account: str) -> LockState:
    """请求入口处的检查：next_attempt 模式下把“已攒满失败次数”的账号就地锁住。

    返回锁定状态；未锁定则允许继续校验密码。
    """
    state = lock_state(account)
    if state.locked:
        return state
    if settings.LOGIN_LOCK_AFTER == "next_attempt":
        fails = cache.get(_fail_key(account))
        if fails is not None and int(fails) >= settings.LOGIN_MAX_FAIL:
            _lock(account)
            return lock_state(account)
    return LockState(locked=False, remaining_seconds=0)


def clear(account: str) -> None:
    cache.delete(_fail_key(account), _lock_key(account))


def remaining_lock_seconds(account: str) -> int:
    remaining = cache.ttl(_lock_key(account))
    return remaining if remaining and remaining > 0 else 0
