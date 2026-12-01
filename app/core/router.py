"""路由汇总：业务接口 `/api/v1`，健康检查裸路径。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api import health

api_router = APIRouter()
api_router.include_router(health.router)
