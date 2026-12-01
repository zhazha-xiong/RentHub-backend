"""数据库 engine 与会话。

同步 Session（02 与 01 都定了不引异步）。事务边界在 services 层，
这里只负责拿会话、给依赖、健康检查。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=5,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_db() -> Iterator[Session]:
    """FastAPI 依赖：只负责生命周期，不提交事务（提交在 service）。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ping_database() -> tuple[bool, str | None]:
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1"))
    except Exception as exc:
        return False, str(exc)
    return True, None


def table_names() -> set[str]:
    """测试与种子脚本用：当前库里的表名。"""
    with engine.connect() as conn:
        rows = conn.execute(
            text("select tablename from pg_tables where schemaname = 'public'")
        ).scalars()
        return set(rows)


def engine_info() -> dict[str, Any]:
    return {"url": engine.url.render_as_string(hide_password=True)}
