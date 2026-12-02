"""应用装配：路由、中间件、异常处理器、生命周期。

约定：业务接口统一挂 `/api/v1`，健康检查不带前缀。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.openapi_examples import apply_to as apply_examples
from app.core.responses import TraceMiddleware, configure_logging, install_exception_handlers
from app.core.router import api_router
from app.core.scheduler import shutdown as stop_scheduler
from app.core.scheduler import start as start_scheduler


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    # 定时任务跑在进程内（01 号文档：单进程 uvicorn）；测试环境不启动
    if settings.ENV != "test":
        start_scheduler()
    yield
    stop_scheduler()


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

    # 联调期前端多为跨域访问（本地 5173 直连服务器），按白名单放行
    origins = settings.cors_origin_list
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Trace-Id"],
        )

    install_exception_handlers(app)
    app.include_router(api_router)

    # OpenAPI 示例：pydantic 在类定义时就固化了 schema，只能在生成后注入
    original_openapi = app.openapi

    def openapi_with_examples() -> dict[str, Any]:
        spec = original_openapi()
        apply_examples(spec)
        return spec

    app.openapi = openapi_with_examples  # type: ignore[method-assign]
    return app


app = create_app()
