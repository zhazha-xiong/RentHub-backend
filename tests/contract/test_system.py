"""M0 契约：健康检查与统一错误响应的形状。

需要真实 PostgreSQL 与 Redis 的用例标 `db`；只验错误响应形状的用例不依赖库。
"""

from __future__ import annotations

import pytest
from app.core.responses import install_exception_handlers
from app.main import create_app
from fastapi import FastAPI
from fastapi.testclient import TestClient

FOUR_FIELDS = {"code", "message", "details", "trace_id"}


def test_unknown_path_returns_four_field_error() -> None:
    with TestClient(create_app()) as c:
        resp = c.get("/api/v1/nope")
    assert resp.status_code == 404
    body = resp.json()
    assert set(body) == FOUR_FIELDS
    assert body["code"] == "NOT_FOUND"
    assert body["trace_id"] == resp.headers["X-Trace-Id"]


def test_trace_id_differs_between_requests() -> None:
    with TestClient(create_app()) as c:
        first = c.get("/api/v1/nope")
        second = c.get("/api/v1/nope")
    assert first.headers["X-Trace-Id"] != second.headers["X-Trace-Id"]


def test_incoming_trace_id_is_echoed() -> None:
    """上游带了 trace_id 就沿用它，便于跨服务串日志。"""
    with TestClient(create_app()) as c:
        resp = c.get("/api/v1/nope", headers={"X-Trace-Id": "abc123def456"})
    assert resp.headers["X-Trace-Id"] == "abc123def456"
    assert resp.json()["trace_id"] == "abc123def456"


def test_unhandled_exception_maps_to_internal_error() -> None:
    """未捕获异常统一 500 INTERNAL_ERROR，不把堆栈吐给客户端。"""
    bare = FastAPI()

    @bare.get("/__boom__", include_in_schema=False)
    def _boom() -> None:
        raise RuntimeError("secret stack")

    install_exception_handlers(bare)
    with TestClient(bare, raise_server_exceptions=False) as c:
        resp = c.get("/__boom__")
    assert resp.status_code == 500
    body = resp.json()
    assert set(body) == FOUR_FIELDS
    assert body["code"] == "INTERNAL_ERROR"
    assert "secret stack" not in resp.text


@pytest.mark.db
def test_healthz_ok_when_dependencies_up() -> None:
    with TestClient(create_app()) as c:
        resp = c.get("/healthz")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"status": "ok"}
    assert resp.headers.get("X-Trace-Id")


@pytest.mark.db
def test_healthz_503_when_redis_down(monkeypatch) -> None:
    import app.api.health as health

    monkeypatch.setattr(health, "ping_redis", lambda: (False, "connection refused"))
    with TestClient(create_app()) as c:
        resp = c.get("/healthz")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["dependencies"]["redis"] == "down"
    assert body["dependencies"]["database"] == "ok"


@pytest.mark.db
def test_healthz_503_when_database_down(monkeypatch) -> None:
    import app.api.health as health

    monkeypatch.setattr(health, "ping_database", lambda: (False, "connection refused"))
    with TestClient(create_app()) as c:
        resp = c.get("/healthz")
    assert resp.status_code == 503
    assert resp.json()["dependencies"]["database"] == "down"
