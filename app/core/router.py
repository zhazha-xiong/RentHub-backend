"""路由汇总：业务接口 `/api/v1`，健康检查裸路径。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api import admin, ai, auth, files, health, listings, notifications, orders, qualification

api_router = APIRouter()
api_router.include_router(health.router)

v1 = APIRouter(prefix="/api/v1")
v1.include_router(auth.router)
v1.include_router(auth.users_router)
v1.include_router(listings.meta_router)
v1.include_router(listings.router)
v1.include_router(listings.favorites_router)
v1.include_router(files.router)
v1.include_router(orders.router)
v1.include_router(admin.router)
v1.include_router(qualification.merchant_router)
v1.include_router(qualification.admin_qual_router)
v1.include_router(ai.router)
v1.include_router(notifications.router)
api_router.include_router(v1)
