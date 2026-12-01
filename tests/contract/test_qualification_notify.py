"""验证 M4 遗留的两条「通知」用例现在已可完成。

1. 01「审核动作写 qualification_reviews 并发通知」
2. 03「通过 → 商家收到通知 → 商家可上架房源」
"""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.db, pytest.mark.redis]


def _record(db_session, merchant_id):
    from app.repositories import qualification_repo

    return qualification_repo.get_by_user(db_session, merchant_id)


def _qual_payload():
    return {
        "legal_name": "大连星海房屋中介有限公司",
        "files": [
            {"object_key": "qualifications/1/a.jpg", "file_name": "执照.jpg"}
        ],
    }


def test_approve_writes_review_and_notifies(
    client, db_session, unverified_merchant, unverified_headers, admin_headers
) -> None:
    """审核通过：写一条 qualification_reviews，并发一条通知，商家随后可上架。"""
    from app.repositories import notification_repo, qualification_repo

    from tests.factories import listing_payload

    client.post(
        "/api/v1/merchant/qualification",
        headers=unverified_headers,
        json=_qual_payload(),
    )
    record = _record(db_session, unverified_merchant.id)
    assert record is not None

    resp = client.post(
        f"/api/v1/admin/qualifications/{record.id}/approve", headers=admin_headers
    )
    assert resp.status_code == 200, resp.text

    # 1) 审核流水
    reviews = qualification_repo.reviews_of(db_session, record.id)
    assert len(reviews) == 1
    assert reviews[0].action == "approve"
    assert reviews[0].reviewer_id is not None

    # 2) 站内通知
    notices = notification_repo.list_page(
        db_session, user_id=unverified_merchant.id, limit=20
    )
    titles = [item.title for item in notices]
    assert "资质审核通过" in titles
    approved_notice = next(item for item in notices if item.title == "资质审核通过")
    assert approved_notice.type == "system"
    assert approved_notice.target_type == "qualification"
    assert approved_notice.target_id == record.id

    # 3) 通过后可建房源并上架
    created = client.post(
        "/api/v1/listings", headers=unverified_headers, json=listing_payload()
    )
    assert created.status_code == 201, created.text
    online = client.patch(
        f"/api/v1/listings/{created.json()['id']}/status",
        headers=unverified_headers,
        json={"status": "online"},
    )
    assert online.status_code == 204


def test_reject_writes_review_and_notifies(
    client, db_session, unverified_merchant, unverified_headers, admin_headers
) -> None:
    from app.repositories import notification_repo, qualification_repo

    client.post(
        "/api/v1/merchant/qualification",
        headers=unverified_headers,
        json=_qual_payload(),
    )
    record = _record(db_session, unverified_merchant.id)

    reason = "营业执照照片模糊不清，请重新上传"
    client.post(
        f"/api/v1/admin/qualifications/{record.id}/reject",
        headers=admin_headers,
        json={"reason": reason},
    )

    reviews = qualification_repo.reviews_of(db_session, record.id)
    assert reviews[0].action == "reject"
    assert reviews[0].reason == reason

    notices = notification_repo.list_page(
        db_session, user_id=unverified_merchant.id, limit=20
    )
    rejected = next(item for item in notices if item.title == "资质审核未通过")
    assert reason in rejected.body


def test_review_records_flow_order(
    client, db_session, unverified_merchant, unverified_headers, admin_headers
) -> None:
    """提交 → 驳回 → 重提 → 通过：两条审核流水，按时间倒序（通过在前）。"""
    from app.repositories import qualification_repo

    client.post(
        "/api/v1/merchant/qualification",
        headers=unverified_headers,
        json=_qual_payload(),
    )
    record = _record(db_session, unverified_merchant.id)

    client.post(
        f"/api/v1/admin/qualifications/{record.id}/reject",
        headers=admin_headers,
        json={"reason": "材料不清晰，请重新提交一次"},
    )
    client.post(
        "/api/v1/merchant/qualification",
        headers=unverified_headers,
        json=_qual_payload(),
    )
    client.post(f"/api/v1/admin/qualifications/{record.id}/approve", headers=admin_headers)

    detail = client.get(
        "/api/v1/merchant/qualification", headers=unverified_headers
    ).json()
    actions = [item["action"] for item in detail["reviews"]]
    assert len(actions) == 2, f"实际 {actions}"  # 一条驳回 + 一条通过
    assert actions == ["approve", "reject"], "应按时间倒序"

    assert len(qualification_repo.reviews_of(db_session, record.id)) == 2
