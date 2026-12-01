"""应用装配：路由、中间件、异常处理器、生命周期。

约定：业务接口统一挂 `/api/v1`，健康检查不带前缀。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.responses import TraceMiddleware, configure_logging, install_exception_handlers
from app.core.router import api_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="RentHub 后端",
        version="0.1.0",
        description="RentHub 智能房屋租赁平台后端接口。契约见 docs/backend/02-契约与数据模型.md",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )
    app.add_middleware(TraceMiddleware)
    install_exception_handlers(app)
    app.include_router(api_router)
    return app


app = create_app()
