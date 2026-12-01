"""M4 契约：资质提交、审核、闸门与重新提交（02 第 3.5 节）。

两类商家 fixture：
- `merchant` / `merchant_headers`：资质已 `approved`，用于「能正常经营」的用例；
- `unverified_merchant` / `unverified_headers`：无任何资质记录，用于闸门拒绝路径。
"""

from __future__ import annotations

import pytest

from tests.factories import listing_payload

pytestmark = [pytest.mark.db, pytest.mark.redis]


def qual_payload(**overrides):
    payload = {
        "legal_name": "大连星海房屋中介有限公司",
        "shop_name": "星海地产",
        "contact_phone": "13800138000",
        "shop_intro": "本地十年门店，主营沙河口与高新园区整租房源。",
        "files": [
            {
                "object_key": "qualifications/1/license.jpg",
                "file_name": "营业执照.jpg",
                "file_type": "business_license",
            }
        ],
    }
    payload.update(overrides)
    return payload


def _record(db_session, merchant_id):
    from app.repositories import qualification_repo

    return qualification_repo.get_by_user(db_session, merchant_id)


# ------------------------------------------------------------------ 商家侧


def test_get_qualification_before_submit(client, unverified_headers) -> None:
    resp = client.get("/api/v1/merchant/qualification", headers=unverified_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "not_submitted"
    assert body["files"] == []
    assert body["submitted_at"] is None


def test_submit_qualification(client, unverified_headers) -> None:
    resp = client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "pending"
    assert body["submitted_at"] is not None
    assert body["legal_name"] == "大连星海房屋中介有限公司"
    assert len(body["files"]) == 1
    assert body["files"][0]["url"].startswith("/api/v1/files/")


def test_submit_requires_files(client, unverified_headers) -> None:
    resp = client.post(
        "/api/v1/merchant/qualification",
        headers=unverified_headers,
        json=qual_payload(files=[]),
    )
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"


def test_submit_rejects_oversize_legal_name(client, unverified_headers) -> None:
    resp = client.post(
        "/api/v1/merchant/qualification",
        headers=unverified_headers,
        json=qual_payload(legal_name="超" * 65),
    )
    assert resp.status_code == 422


def test_submit_more_than_five_files(client, unverified_headers) -> None:
    files = [
        {"object_key": f"qualifications/1/{i}.jpg", "file_name": f"{i}.jpg"} for i in range(6)
    ]
    resp = client.post(
        "/api/v1/merchant/qualification",
        headers=unverified_headers,
        json=qual_payload(files=files),
    )
    assert resp.status_code == 422


def test_tenant_cannot_submit(client, tenant_headers) -> None:
    resp = client.post(
        "/api/v1/merchant/qualification", headers=tenant_headers, json=qual_payload()
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_FORBIDDEN"


def test_resubmit_while_pending_returns_409(client, unverified_headers) -> None:
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    again = client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    assert again.status_code == 409
    assert again.json()["code"] == "QUAL_STATUS_INVALID"


# ------------------------------------------------------------------ 管理员审核


def test_admin_list_pending(client, unverified_headers, admin_headers) -> None:
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    resp = client.get(
        "/api/v1/admin/qualifications", headers=admin_headers, params={"status": "pending"}
    )
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "pending"
    assert items[0]["files"]


def test_admin_approve_then_merchant_can_publish(
    client, db_session, unverified_merchant, unverified_headers, admin_headers
) -> None:
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    record = _record(db_session, unverified_merchant.id)

    approved = client.post(
        f"/api/v1/admin/qualifications/{record.id}/approve", headers=admin_headers
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    detail = client.get("/api/v1/merchant/qualification", headers=unverified_headers).json()
    assert detail["status"] == "approved"
    assert detail["reviewed_at"] is not None

    created = client.post(
        "/api/v1/listings", headers=unverified_headers, json=listing_payload()
    )
    assert created.status_code == 201, created.text
    published = client.patch(
        f"/api/v1/listings/{created.json()['id']}/status",
        headers=unverified_headers,
        json={"status": "online"},
    )
    assert published.status_code == 204


def test_reject_reason_too_short(
    client, db_session, unverified_merchant, unverified_headers, admin_headers
) -> None:
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    record = _record(db_session, unverified_merchant.id)

    resp = client.post(
        f"/api/v1/admin/qualifications/{record.id}/reject",
        headers=admin_headers,
        json={"reason": "材料模糊"},
    )
    assert resp.status_code == 422
    assert resp.json()["code"] == "QUAL_REJECT_REASON_REQUIRED"

    detail = client.get("/api/v1/merchant/qualification", headers=unverified_headers).json()
    assert detail["status"] == "pending"


def test_reject_then_resubmit_returns_pending(
    client, db_session, unverified_merchant, unverified_headers, admin_headers
) -> None:
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    record = _record(db_session, unverified_merchant.id)

    reason = "营业执照照片模糊不清，请重新上传清晰版本"
    rejected = client.post(
        f"/api/v1/admin/qualifications/{record.id}/reject",
        headers=admin_headers,
        json={"reason": reason},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["reject_reason"] == reason

    again = client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    assert again.status_code == 201, again.text
    assert again.json()["status"] == "pending"
    assert again.json()["reject_reason"] is None


def test_review_records_in_descending_order(
    client, db_session, unverified_merchant, unverified_headers, admin_headers
) -> None:
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    record = _record(db_session, unverified_merchant.id)
    client.post(
        f"/api/v1/admin/qualifications/{record.id}/reject",
        headers=admin_headers,
        json={"reason": "材料不清晰，请重新提交一次"},
    )
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    client.post(f"/api/v1/admin/qualifications/{record.id}/approve", headers=admin_headers)

    detail = client.get("/api/v1/merchant/qualification", headers=unverified_headers).json()
    actions = [item["action"] for item in detail["reviews"]]
    assert actions == ["approve", "reject"], "审核记录应按时间倒序"


def test_admin_cannot_review_non_pending(
    client, db_session, unverified_merchant, unverified_headers, admin_headers
) -> None:
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    record = _record(db_session, unverified_merchant.id)
    client.post(f"/api/v1/admin/qualifications/{record.id}/approve", headers=admin_headers)

    again = client.post(
        f"/api/v1/admin/qualifications/{record.id}/approve", headers=admin_headers
    )
    assert again.status_code == 409
    assert again.json()["code"] == "QUAL_STATUS_INVALID"


def test_tenant_cannot_review(client, unverified_headers, tenant_headers) -> None:
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    resp = client.get("/api/v1/admin/qualifications", headers=tenant_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_FORBIDDEN"


def test_tenant_cannot_approve_or_reject(
    client, db_session, unverified_merchant, unverified_headers, tenant_headers
) -> None:
    """审核动作本身也要拦住非管理员。"""
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    record = _record(db_session, unverified_merchant.id)

    approved = client.post(
        f"/api/v1/admin/qualifications/{record.id}/approve", headers=tenant_headers
    )
    assert approved.status_code == 403
    assert approved.json()["code"] == "AUTH_FORBIDDEN"

    rejected = client.post(
        f"/api/v1/admin/qualifications/{record.id}/reject",
        headers=tenant_headers,
        json={"reason": "越权尝试驳回该资质记录"},
    )
    assert rejected.status_code == 403
    assert rejected.json()["code"] == "AUTH_FORBIDDEN"

    detail = client.get("/api/v1/merchant/qualification", headers=unverified_headers).json()
    assert detail["status"] == "pending"


# ------------------------------------------------------------------ 资质闸门


def test_create_listing_blocked_without_approval(client, unverified_headers) -> None:
    resp = client.post("/api/v1/listings", headers=unverified_headers, json=listing_payload())
    assert resp.status_code == 403
    assert resp.json()["code"] == "QUAL_NOT_APPROVED"
    assert resp.json()["details"]["qualification_status"] == "not_submitted"


def test_create_listing_blocked_when_pending(client, unverified_headers) -> None:
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    resp = client.post("/api/v1/listings", headers=unverified_headers, json=listing_payload())
    assert resp.status_code == 403
    assert resp.json()["code"] == "QUAL_NOT_APPROVED"
    assert resp.json()["details"]["qualification_status"] == "pending"


def test_approved_merchant_passes_gate(client, merchant_headers) -> None:
    resp = client.post("/api/v1/listings", headers=merchant_headers, json=listing_payload())
    assert resp.status_code == 201


def test_resubmit_after_approved_keeps_listings_online(
    client, db_session, unverified_merchant, unverified_headers, admin_headers
) -> None:
    """已通过后重新提交回到 pending，但在架房源不受影响。"""
    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    record = _record(db_session, unverified_merchant.id)
    client.post(f"/api/v1/admin/qualifications/{record.id}/approve", headers=admin_headers)

    created = client.post(
        "/api/v1/listings", headers=unverified_headers, json=listing_payload()
    ).json()
    client.patch(
        f"/api/v1/listings/{created['id']}/status",
        headers=unverified_headers,
        json={"status": "online"},
    )

    resubmit = client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    assert resubmit.status_code == 201
    assert resubmit.json()["status"] == "pending"

    detail = client.get(f"/api/v1/listings/{created['id']}", headers=unverified_headers)
    assert detail.status_code == 200
    assert detail.json()["status"] == "online"


# ------------------------------------------------------------------ 与其它模块联动


def test_brief_shows_qualification_status(
    client, db_session, unverified_merchant, unverified_headers, admin_headers
) -> None:
    before = client.get("/api/v1/auth/me", headers=unverified_headers).json()
    assert before["qualification_status"] == "not_submitted"

    client.post(
        "/api/v1/merchant/qualification", headers=unverified_headers, json=qual_payload()
    )
    record = _record(db_session, unverified_merchant.id)
    client.post(f"/api/v1/admin/qualifications/{record.id}/approve", headers=admin_headers)

    after = client.get("/api/v1/auth/me", headers=unverified_headers).json()
    assert after["qualification_status"] == "approved"


def test_search_trust_component_uses_qualification(
    client, db_session, merchant, monkeypatch
) -> None:
    """资质通过的商家在综合排序里拿到 merchant 分量的满分。"""
    from app.core.config import settings
    from app.services import search_service

    from tests.factories import make_listing

    listing = make_listing(db_session, merchant.id, status="online")

    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_FRESH", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_PRICE", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_TEXT", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_POPULARITY", 0.0, raising=False)
    monkeypatch.setattr(settings, "COMPOSITE_WEIGHT_TRUST", 1.0, raising=False)

    statuses = search_service.verification_map(db_session, [merchant.id])
    assert statuses[merchant.id] == "approved"
    score = search_service.composite_scores(
        [listing], statuses, {merchant.id: "active"}
    )[listing.id]
    assert score == pytest.approx(1.0)
