"""M7 端到端剧本（03 第 9 章 E2E-01…E2E-06）。

每条剧本跨多个模块，最后回到数据库或接口核对状态。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from tests.factories import listing_payload
from tests.order_factories import order_payload

pytestmark = [pytest.mark.db, pytest.mark.redis]


def _register_login(client, account: str, role: str) -> dict[str, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={"account": account, "password": "Passw0rd123", "role": role},
    )
    assert reg.status_code == 201, reg.text
    login = client.post(
        "/api/v1/auth/login",
        json={"account": account, "password": "Passw0rd123", "role": role},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _admin_headers(client, db_session) -> dict[str, str]:
    from app.core.security import hash_password
    from app.models.user import User

    account = "e2eadmin"
    user = db_session.execute(
        __import__("sqlalchemy").select(User).where(User.account == account)
    ).scalar_one_or_none()
    if user is None:
        db_session.add(
            User(
                account=account,
                password_hash=hash_password("Passw0rd123"),
                role="admin",
                nickname="E2E管理员",
            )
        )
        db_session.flush()

    login = client.post(
        "/api/v1/auth/login",
        json={"account": account, "password": "Passw0rd123", "role": "admin"},
    )
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _approve_merchant(client, db_session, merchant_id: int, admin_headers) -> None:
    from app.repositories import qualification_repo

    record = qualification_repo.get_by_user(db_session, merchant_id)
    assert record is not None
    resp = client.post(
        f"/api/v1/admin/qualifications/{record.id}/approve", headers=admin_headers
    )
    assert resp.status_code == 200, resp.text


def _submit_qualification(client, headers) -> None:
    resp = client.post(
        "/api/v1/merchant/qualification",
        headers=headers,
        json={
            "legal_name": "大连E2E房屋中介有限公司",
            "files": [
                {"object_key": "qualifications/1/license.jpg", "file_name": "执照.jpg"}
            ],
        },
    )
    assert resp.status_code == 201, resp.text


# ------------------------------------------------------------------ E2E-01


def test_e2e01_tenant_full_rental_flow(client, db_session) -> None:
    """注册租客 → 登录 → 列表筛选 → 详情 → 收藏 → 下单 → 支付 → 接单 → 完成。"""
    admin = _admin_headers(client, db_session)

    merchant_headers = _register_login(client, "e2emch01", "merchant")
    merchant_id = client.get("/api/v1/auth/me", headers=merchant_headers).json()["id"]
    _submit_qualification(client, merchant_headers)
    _approve_merchant(client, db_session, merchant_id, admin)

    created = client.post(
        "/api/v1/listings",
        headers=merchant_headers,
        json=listing_payload(title="E2E 房源", rent=320000, deposit=320000),
    )
    assert created.status_code == 201, created.text
    listing_id = created.json()["id"]
    assert (
        client.patch(
            f"/api/v1/listings/{listing_id}/status",
            headers=merchant_headers,
            json={"status": "online"},
        ).status_code
        == 204
    )

    tenant_headers = _register_login(client, "e2etnt01", "tenant")

    # 列表筛选
    listed = client.get(
        "/api/v1/listings", params={"region": "210204", "limit": 50}
    ).json()["items"]
    assert listing_id in [item["id"] for item in listed]

    # 详情
    detail = client.get(f"/api/v1/listings/{listing_id}")
    assert detail.status_code == 200
    assert detail.json()["price"]["rent"] == 320000

    # 收藏
    assert (
        client.post(f"/api/v1/favorites/{listing_id}", headers=tenant_headers).status_code
        == 204
    )
    favorites = client.get("/api/v1/favorites", headers=tenant_headers).json()["items"]
    assert listing_id in [item["id"] for item in favorites]

    # 下单
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing_id, **order_payload(months=12)},
    )
    assert order.status_code == 201, order.text
    order_id = order.json()["id"]
    assert order.json()["status"] == "pending"

    # 支付
    pay = client.post(
        f"/api/v1/orders/{order_id}/pay",
        headers={**tenant_headers, "Idempotency-Key": "e2e01-pay"},
    )
    assert pay.status_code == 200
    assert pay.json()["amount"] == order.json()["total_amount"]

    # 接单
    confirmed = client.post(f"/api/v1/orders/{order_id}/confirm", headers=merchant_headers)
    assert confirmed.json()["status"] == "confirmed"

    # 完成
    done = client.post(f"/api/v1/orders/{order_id}/complete", headers=merchant_headers)
    assert done.json()["status"] == "completed"

    # 租客收到接单与完成两条通知
    notices = client.get("/api/v1/notifications", headers=tenant_headers).json()["items"]
    titles = [item["title"] for item in notices]
    assert titles.count("商家已接单") == 1
    assert titles.count("订单已完成") == 1


# ------------------------------------------------------------------ E2E-02


def test_e2e02_merchant_onboarding_to_first_order(client, db_session) -> None:
    """注册商家 → 提交资质 → 管理员通过 → 建房源草稿 → 传图 → 上架 → 租客下单 → 接单 → 完成。"""
    admin = _admin_headers(client, db_session)

    merchant_headers = _register_login(client, "e2emch02", "merchant")
    merchant_id = client.get("/api/v1/auth/me", headers=merchant_headers).json()["id"]

    # 未过资质不能建房源
    blocked = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload()
    )
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "QUAL_NOT_APPROVED"

    _submit_qualification(client, merchant_headers)
    _approve_merchant(client, db_session, merchant_id, admin)

    # 草稿 → 带图 → 上架
    draft = client.post(
        "/api/v1/listings",
        headers=merchant_headers,
        json=listing_payload(title="E2E02 房源", images=["listings/1/a.jpg"]),
    )
    assert draft.status_code == 201
    assert draft.json()["status"] == "draft"
    listing_id = draft.json()["id"]

    assert (
        client.patch(
            f"/api/v1/listings/{listing_id}/status",
            headers=merchant_headers,
            json={"status": "online"},
        ).status_code
        == 204
    )

    tenant_headers = _register_login(client, "e2etnt02", "tenant")
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing_id, **order_payload()},
    )
    assert order.status_code == 201
    order_id = order.json()["id"]

    assert (
        client.post(f"/api/v1/orders/{order_id}/confirm", headers=merchant_headers).json()[
            "status"
        ]
        == "confirmed"
    )
    assert (
        client.post(f"/api/v1/orders/{order_id}/complete", headers=merchant_headers).json()[
            "status"
        ]
        == "completed"
    )


# ------------------------------------------------------------------ E2E-03


def test_e2e03_qualification_reject_and_resubmit(client, db_session) -> None:
    """提交 → 驳回（≥10 字）→ 通知 → 重新提交 → pending → 通过 → 建房源成功。"""
    from app.repositories import notification_repo, qualification_repo

    admin = _admin_headers(client, db_session)
    merchant_headers = _register_login(client, "e2emch03", "merchant")
    merchant_id = client.get("/api/v1/auth/me", headers=merchant_headers).json()["id"]

    _submit_qualification(client, merchant_headers)
    record = qualification_repo.get_by_user(db_session, merchant_id)

    reason = "营业执照照片模糊不清，请重新上传清晰版本"
    rejected = client.post(
        f"/api/v1/admin/qualifications/{record.id}/reject",
        headers=admin,
        json={"reason": reason},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    notices = notification_repo.list_page(db_session, user_id=merchant_id, limit=20)
    assert any(item.title == "资质审核未通过" for item in notices)

    _submit_qualification(client, merchant_headers)
    detail = client.get("/api/v1/merchant/qualification", headers=merchant_headers).json()
    assert detail["status"] == "pending"

    _approve_merchant(client, db_session, merchant_id, admin)

    created = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload()
    )
    assert created.status_code == 201

    # 审核记录两条（驳回 + 通过），时间倒序
    final = client.get("/api/v1/merchant/qualification", headers=merchant_headers).json()
    actions = [item["action"] for item in final["reviews"]]
    assert actions == ["approve", "reject"]


# ------------------------------------------------------------------ E2E-04


def test_e2e04_reject_refund_loop(client, db_session) -> None:
    """下单 → 支付 → 拒单 → rejected、房源回 online、退款一条 → 另一租客可再下单。"""
    admin = _admin_headers(client, db_session)
    merchant_headers = _register_login(client, "e2emch04", "merchant")
    merchant_id = client.get("/api/v1/auth/me", headers=merchant_headers).json()["id"]
    _submit_qualification(client, merchant_headers)
    _approve_merchant(client, db_session, merchant_id, admin)

    created = client.post(
        "/api/v1/listings",
        headers=merchant_headers,
        json=listing_payload(title="E2E04 房源"),
    ).json()
    listing_id = created["id"]
    client.patch(
        f"/api/v1/listings/{listing_id}/status",
        headers=merchant_headers,
        json={"status": "online"},
    )

    tenant_a = _register_login(client, "e2etnt04a", "tenant")
    order = client.post(
        "/api/v1/orders",
        headers=tenant_a,
        json={"listing_id": listing_id, **order_payload()},
    ).json()
    client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_a, "Idempotency-Key": "e2e04-pay"},
    )

    reason = "房东临时自住"
    rejected = client.post(
        f"/api/v1/orders/{order['id']}/reject",
        headers=merchant_headers,
        json={"reason": reason},
    )
    assert rejected.json()["status"] == "rejected"

    refunds = [p for p in rejected.json()["payments"] if p["type"] == "refund"]
    assert len(refunds) == 1

    detail = client.get(f"/api/v1/listings/{listing_id}")
    assert detail.json()["status"] == "online"

    tenant_b = _register_login(client, "e2etnt04b", "tenant")
    again = client.post(
        "/api/v1/orders",
        headers=tenant_b,
        json={"listing_id": listing_id, **order_payload()},
    )
    assert again.status_code == 201


# ------------------------------------------------------------------ E2E-05


def test_e2e05_overdue_order_cleanup(client, db_session) -> None:
    """下单支付 → created_at 提前 25 小时 → 清理任务 → cancelled、房源 online、退款一条、通知。"""
    from app.models.order import Order
    from app.repositories import notification_repo
    from app.services import jobs

    admin = _admin_headers(client, db_session)
    merchant_headers = _register_login(client, "e2emch05", "merchant")
    merchant_id = client.get("/api/v1/auth/me", headers=merchant_headers).json()["id"]
    _submit_qualification(client, merchant_headers)
    _approve_merchant(client, db_session, merchant_id, admin)

    created = client.post(
        "/api/v1/listings",
        headers=merchant_headers,
        json=listing_payload(title="E2E05 房源"),
    ).json()
    listing_id = created["id"]
    client.patch(
        f"/api/v1/listings/{listing_id}/status",
        headers=merchant_headers,
        json={"status": "online"},
    )

    tenant_headers = _register_login(client, "e2etnt05", "tenant")
    tenant_id = client.get("/api/v1/auth/me", headers=tenant_headers).json()["id"]
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing_id, **order_payload()},
    ).json()
    client.post(
        f"/api/v1/orders/{order['id']}/pay",
        headers={**tenant_headers, "Idempotency-Key": "e2e05-pay"},
    )

    # 把 created_at 提前 25 小时
    row = db_session.get(Order, order["id"])
    assert row is not None
    row.created_at = datetime.now(UTC) - timedelta(hours=25)
    db_session.flush()

    result = jobs.run_cleanup_only(db_session)
    assert result["status"] == "ok"
    assert result["cleanup"]["cancelled"] == 1

    db_session.expire_all()
    refreshed = db_session.get(Order, order["id"])
    assert refreshed is not None
    assert refreshed.status == "cancelled"

    listing_detail = client.get(f"/api/v1/listings/{listing_id}")
    assert listing_detail.json()["status"] == "online"

    payments = client.get(
        f"/api/v1/orders/{order['id']}/payments", headers=tenant_headers
    ).json()["items"]
    assert len([p for p in payments if p["type"] == "refund"]) == 1

    notices = notification_repo.list_page(db_session, user_id=tenant_id, limit=20)
    assert any(item.title == "订单已超时取消" for item in notices)


# ------------------------------------------------------------------ E2E-07


def test_e2e07_copy_candidate_applied_to_listing(client, db_session, monkeypatch) -> None:
    """AI 生成候选 → 商家选一条 → 房源标题更新为该条。

    后端侧的可验证链路：`POST /ai/copy` 拿候选，
    选中后随 `PATCH /listings/{id}` 一起提交，最后读详情确认已生效。
    """
    from app.services import ai_client

    admin = _admin_headers(client, db_session)
    merchant_headers = _register_login(client, "e2emch07", "merchant")
    merchant_id = client.get("/api/v1/auth/me", headers=merchant_headers).json()["id"]
    _submit_qualification(client, merchant_headers)
    _approve_merchant(client, db_session, merchant_id, admin)

    created = client.post(
        "/api/v1/listings",
        headers=merchant_headers,
        json=listing_payload(title="待改标题", community="星海人家", rooms=2),
    ).json()
    listing_id = created["id"]

    def _fake_complete(_messages):
        # 三条候选都只引用已填字段（小区已填），因此都 valid
        return "星海人家精装两室\n\n沙河口两室整租\n\n采光通透两室好房"

    monkeypatch.setattr(ai_client, "complete", _fake_complete)

    resp = client.post(
        "/api/v1/ai/copy",
        headers=merchant_headers,
        json={"listing_id": listing_id, "field": "title"},
    )
    assert resp.status_code == 200, resp.text
    candidates = resp.json()["candidates"]
    assert len(candidates) == 3
    valid = [item for item in candidates if item["valid"]]
    assert valid, "至少应有一条可用的候选"

    chosen = valid[0]["text"]
    applied = client.patch(
        f"/api/v1/listings/{listing_id}",
        headers=merchant_headers,
        json={"title": chosen},
    )
    assert applied.status_code == 200, applied.text

    detail = client.get(f"/api/v1/listings/{listing_id}", headers=merchant_headers).json()
    assert detail["title"] == chosen


# ------------------------------------------------------------------ E2E-06


def test_e2e06_ai_find_to_order(client, db_session, monkeypatch) -> None:
    """AI 对话抽条件 → 候选卡片 → 点卡片下单 → 会话落库且候选 id 与下单房源一致。"""
    from app.services import ai_client

    admin = _admin_headers(client, db_session)
    merchant_headers = _register_login(client, "e2emch06", "merchant")
    merchant_id = client.get("/api/v1/auth/me", headers=merchant_headers).json()["id"]
    _submit_qualification(client, merchant_headers)
    _approve_merchant(client, db_session, merchant_id, admin)

    created = client.post(
        "/api/v1/listings",
        headers=merchant_headers,
        json=listing_payload(title="E2E06 房源", rooms=2, rent=280000),
    ).json()
    listing_id = created["id"]
    client.patch(
        f"/api/v1/listings/{listing_id}/status",
        headers=merchant_headers,
        json={"status": "online"},
    )

    monkeypatch.setattr(ai_client, "enabled", lambda: False)

    tenant_headers = _register_login(client, "e2etnt06", "tenant")
    resp = client.post(
        "/api/v1/ai/chat",
        headers=tenant_headers,
        json={"scene": "find_house", "message": "沙河口 两室 3000 以内"},
    )
    assert resp.status_code == 200

    events: dict[str, dict] = {}
    for block in resp.text.split("\n\n"):
        name = None
        data = None
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data = json.loads(line[len("data:") :].strip())
        if name and data is not None:
            events[name] = data

    assert "cards" in events
    cards = events["cards"]["items"]
    assert 1 <= len(cards) <= 4
    assert listing_id in [item["id"] for item in cards]

    # 用卡片里的 id 下单
    order = client.post(
        "/api/v1/orders",
        headers=tenant_headers,
        json={"listing_id": listing_id, **order_payload()},
    )
    assert order.status_code == 201

    # 会话消息完整落库
    session_id = events["done"]["session_id"]
    messages = client.get(
        f"/api/v1/ai/sessions/{session_id}/messages", headers=tenant_headers
    ).json()["items"]
    assert len(messages) == 2
    assert messages[0]["role"] == "user"
    assert messages[1]["payload"]["cards"][0]["id"] == order.json()["listing_id"]
