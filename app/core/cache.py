"""Redis 客户端与常用操作。

登录失败计数、令牌黑名单都用这一层，业务侧不要直接碰 redis。
"""

from __future__ import annotations

import json
from typing import Any, cast

import redis

from app.core.config import settings

_client: redis.Redis | None = None


def get_client() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
            health_check_interval=30,
        )
    return _client


def reset_client() -> None:
    """测试里切换 Redis 连接或清理状态时用。"""
    global _client
    if _client is not None:
        _client.close()
        _client = None


def ping_redis() -> tuple[bool, str | None]:
    try:
        get_client().ping()
    except Exception as exc:
        return False, str(exc)
    return True, None


def incr_with_ttl(key: str, ttl: int) -> int:
    """自增并在首次创建时设置过期。返回自增后的值。"""
    pipe = get_client().pipeline()
    pipe.incr(key)
    pipe.expire(key, ttl, nx=True)
    value, _ = pipe.execute()
    return int(value)


def set_json(key: str, value: Any, ttl: int | None = None) -> None:
    get_client().set(key, json.dumps(value, ensure_ascii=False), ex=ttl)


def get_json(key: str) -> Any | None:
    raw = cast(str | None, get_client().get(key))
    if raw is None:
        return None
    return json.loads(raw)


def delete(*keys: str) -> int:
    if not keys:
        return 0
    return int(cast(int, get_client().delete(*keys)))


def exists(key: str) -> bool:
    return bool(get_client().exists(key))


def set_with_ttl(key: str, value: str, ttl: int) -> None:
    get_client().set(key, value, ex=ttl)


def get(key: str) -> str | None:
    return cast(str | None, get_client().get(key))


def ttl(key: str) -> int:
    return int(cast(int, get_client().ttl(key)))
