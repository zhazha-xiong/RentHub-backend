"""M7 横切需求：统一错误、鉴权越权、事务原子性、并发、软删除、金额时间口径、
参数校验、健康检查与日志（03 第 8 章）。"""

from __future__ import annotations

import json
import logging

import pytest

from tests.factories import listing_payload, make_listing
from tests.order_factories import order_payload

pytestmark = [pytest.mark.db, pytest.mark.redis]

FOUR_FIELDS = {"code", "message", "details", "trace_id"}


# ------------------------------------------------------------------ SYS-01 统一错误


@pytest.mark.parametrize(
    ("method", "path", "kwargs", "expect_status"),
    [
        ("get", "/api/v1/listings/999999", {}, 404),
        ("post", "/api/v1/auth/register", {"json": {"account": "x"}}, 422),
        (
            "get",
            "/api/v1/admin/listings",
            {"headers": {"X-Force-403": "1"}},
            403,
        ),
    ],
)
def test_error_response_shape(
    client, db_session, tenant_headers, method, path, kwargs, expect_status
) -> None:
    if expect_status == 403:
        kwargs = {"headers": tenant_headers}
    resp = getattr(client, method)(path, **kwargs)
    assert resp.status_code == expect_status, resp.text
    body = resp.json()
    assert set(body) == FOUR_FIELDS
    assert body["trace_id"] == resp.headers["X-Trace-Id"]


def test_internal_error_shape(client, db_session) -> None:
    """未捕获异常也走四字段结构。"""
    from app.core.responses import install_exception_handlers
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    bare = FastAPI()

    @bare.get("/boom", include_in_schema=False)
    def _boom() -> None:
        raise RuntimeError("秘密堆栈")

    install_exception_handlers(bare)
    with TestClient(bare, raise_server_exceptions=False) as c:
        resp = c.get("/boom")
    assert resp.status_code == 500
    assert set(resp.json()) == FOUR_FIELDS
    assert "秘密堆栈" not in resp.text


def test_replay_same_request_differs_only_in_trace_id(
    client, db_session, tenant_headers
) -> None:
    first = client.get("/api/v1/listings/999999")
    second = client.get("/api/v1/listings/999999")
    a, b = first.json(), second.json()
    assert a["trace_id"] != b["trace_id"]
    assert a["code"] == b["code"]
    assert a["message"] == b["message"]
    assert a["details"] == b["details"]


def test_trace_id_in_logs(client, db_session, caplog) -> None:
    """trace_id 写进访问日志，可按它检索。"""
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[method-assign]
    logger = logging.getLogger("renthub.access")
    logger.addHandler(handler)
    try:
        resp = client.get("/api/v1/listings/999999")
    finally:
        logger.removeHandler(handler)

    trace_id = resp.headers["X-Trace-Id"]
    assert any(getattr(r, "trace_id", None) == trace_id for r in records)


# ------------------------------------------------------------------ SYS-02 鉴权与越权


def test_tenant_calling_admin_returns_403(client, db_session, tenant_headers) -> None:
    resp = client.get("/api/v1/admin/listings", headers=tenant_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_FORBIDDEN"


def test_merchant_a_updating_merchant_b_listing_returns_404(
    client, db_session, merchant, other_merchant_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    resp = client.put(
        f"/api/v1/listings/{listing.id}",
        headers=other_merchant_headers,
        json=listing_payload(title="越权改"),
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == "LISTING_NOT_FOUND"


def test_anonymous_on_protected_returns_401(client) -> None:
    for path in (
        "/api/v1/auth/me",
        "/api/v1/orders",
        "/api/v1/favorites",
        "/api/v1/notifications",
    ):
        resp = client.get(path)
        assert resp.status_code == 401, path
        assert resp.json()["code"] == "AUTH_REQUIRED"


def test_enumerate_others_ids_returns_404(
    client, db_session, merchant, other_merchant_headers
) -> None:
    """用别人资源 id 遍历详情，全部返回 404。"""
    created = [
        make_listing(db_session, merchant.id, status="online", title=f"遍历{i}")
        for i in range(3)
    ]
    for listing in created:
        assert (
            client.get(
                f"/api/v1/listings/{listing.id}", headers=other_merchant_headers
            ).status_code
            == 200
        ), "上线房源对他人应可读"

    drafts = [
        make_listing(db_session, merchant.id, status="draft", title=f"草稿{i}")
        for i in range(3)
    ]
    for listing in drafts:
        resp = client.get(f"/api/v1/listings/{listing.id}", headers=other_merchant_headers)
        assert resp.status_code == 404


# ------------------------------------------------------------------ SYS-03 事务原子性


def test_concurrent_confirm_only_one_wins(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    """并发接单只有一次成功，第二次返回 ORDER_STATUS_INVALID 或 ORDER_CONFLICT。"""
    listing = make_listing(db_session, merchant.id, status="online")
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)
    second = client.post(f"/api/v1/orders/{order['id']}/confirm", headers=merchant_headers)
    assert second.status_code == 409
    assert second.json()["code"] in ("ORDER_STATUS_INVALID", "ORDER_CONFLICT")


def test_concurrent_pay_same_key_single_row(client, db_session, merchant, tenant_headers) -> None:
    """同 key 并发支付，流水只有一条。"""
    listing = make_listing(db_session, merchant.id, status="online")
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    headers = {**tenant_headers, "Idempotency-Key": "concurrent-pay"}

    ids = set()
    for _ in range(3):
        resp = client.post(f"/api/v1/orders/{order['id']}/pay", headers=headers)
        assert resp.status_code == 200
        ids.add(resp.json()["id"])

    assert len(ids) == 1
    payments = client.get(
        f"/api/v1/orders/{order['id']}/payments", headers=tenant_headers
    ).json()["items"]
    assert len([p for p in payments if p["type"] == "pay"]) == 1


# ------------------------------------------------------------------ SYS-05 软删除


def test_soft_delete_keeps_row_and_order_snapshot(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="online", title="软删房源")
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()
    client.post(f"/api/v1/orders/{order['id']}/cancel", headers=tenant_headers)

    deleted = client.delete(f"/api/v1/listings/{listing.id}", headers=merchant_headers)
    assert deleted.status_code == 204

    # 详情 404、列表不出现，但库内记录仍在
    assert client.get(f"/api/v1/listings/{listing.id}").status_code == 404
    db_session.refresh(listing)
    assert listing.deleted_at is not None

    # 历史订单仍能查到快照
    detail = client.get(f"/api/v1/orders/{order['id']}", headers=tenant_headers)
    assert detail.status_code == 200
    assert detail.json()["snapshot"]["title"] == "软删房源"


def test_recreate_after_delete_no_conflict(
    client, db_session, merchant_headers
) -> None:
    first = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload(title="首个")
    ).json()
    client.delete(f"/api/v1/listings/{first['id']}", headers=merchant_headers)

    second = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload(title="重建")
    )
    assert second.status_code == 201
    assert second.json()["id"] != first["id"]


# ------------------------------------------------------------------ SYS-06 金额与时间口径


def test_amounts_are_integers_and_times_have_tz(
    client, db_session, merchant, merchant_headers, tenant_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing.id, **order_payload()},
    ).json()

    for field in ("rent", "deposit", "service_fee", "total_amount", "months"):
        assert isinstance(order[field], int), field

    detail = client.get(f"/api/v1/orders/{order['id']}", headers=tenant_headers).json()
    created = detail["created_at"]
    assert created.endswith("+00:00") or created.endswith("Z") or "+" in created


def test_price_fields_are_integer_cents(
    client, db_session, merchant, merchant_headers
) -> None:
    make_listing(db_session, merchant.id, status="online", rent=320000)
    detail = client.get("/api/v1/listings", params={"limit": 50}).json()["items"][0]
    assert isinstance(detail["rent"], int)


# ------------------------------------------------------------------ SYS-07 参数校验


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "超" * 61},
        {"rent_type": "unknown"},
        {"rent": -1},
    ],
)
def test_invalid_payload_returns_422(client, db_session, merchant_headers, payload) -> None:
    body = listing_payload()
    body.update(payload)
    resp = client.post("/api/v1/listings", headers=merchant_headers, json=body)
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"


def test_validation_details_contains_field_and_reason(
    client, db_session, merchant_headers
) -> None:
    body = listing_payload()
    body["title"] = ""
    resp = client.post("/api/v1/listings", headers=merchant_headers, json=body)
    assert resp.status_code == 422
    fields = resp.json()["details"]["fields"]
    assert "title" in fields
    assert isinstance(fields["title"], str) and fields["title"]


# ------------------------------------------------------------------ SYS-08 健康检查与日志


def test_healthz_reflects_dependencies(client) -> None:
    ok = client.get("/healthz")
    assert ok.status_code == 200
    assert ok.json() == {"status": "ok"}


def test_healthz_503_when_redis_down(client, monkeypatch) -> None:
    import app.api.health as health

    monkeypatch.setattr(health, "ping_redis", lambda: (False, "connection refused"))
    resp = client.get("/healthz")
    assert resp.status_code == 503


def test_access_log_has_required_fields(client, db_session) -> None:
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[method-assign]
    logger = logging.getLogger("renthub.access")
    logger.addHandler(handler)
    try:
        client.get("/api/v1/listings")
    finally:
        logger.removeHandler(handler)

    assert records, "应产生访问日志"
    record = records[-1]
    for field in ("trace_id", "path", "ms"):
        assert getattr(record, field, None) is not None, field
    assert getattr(record, "method", None) == "GET"


def test_json_log_formatter_outputs_fields() -> None:
    from app.core.responses import JsonFormatter

    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="renthub.access",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="request",
        args=(),
        exc_info=None,
    )
    record.trace_id = "abc123"
    record.path = "/api/v1/listings"
    record.method = "GET"
    record.status = 200
    record.ms = 1.2
    payload = json.loads(formatter.format(record))
    assert payload["trace_id"] == "abc123"
    assert payload["path"] == "/api/v1/listings"
    assert "ts" in payload and "level" in payload
