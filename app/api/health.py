"""健康检查与依赖连通性探测。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response

from app.core.cache import ping_redis
from app.core.db import ping_database

router = APIRouter()


@router.get("/healthz", tags=["system"], summary="健康检查")
def healthz(response: Response) -> dict[str, Any]:
    """数据库与 Redis 任一不通返回 503，并指出是哪一项。"""
    db_ok, db_err = ping_database()
    redis_ok, redis_err = ping_redis()
    healthy = db_ok and redis_ok
    if not healthy:
        response.status_code = 503

    body: dict[str, Any] = {"status": "ok" if healthy else "degraded"}
    if not healthy:
        dependencies: dict[str, str] = {
            "database": "ok" if db_ok else "down",
            "redis": "ok" if redis_ok else "down",
        }
        if db_err:
            dependencies["database_error"] = db_err[:200]
        if redis_err:
            dependencies["redis_error"] = redis_err[:200]
        body["dependencies"] = dependencies
    return body
