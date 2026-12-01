"""契约变更：区分「账号禁用」与「令牌失效」两种拒绝。

- 账号被禁用 → 403 `AUTH_ACCOUNT_DISABLED`（令牌本身有效，是账号状态不允许）
- 令牌因改密、登出、过期失效 → 401 `AUTH_REQUIRED`
"""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.db, pytest.mark.redis]

PASSWORD = "Passw0rd123"


def test_disabled_account_login_returns_403(
    client, db_session, merchant, merchant_headers, admin_headers
) -> None:
    """禁用后用正确密码登录返回 403 AUTH_ACCOUNT_DISABLED。"""
    client.post(f"/api/v1/admin/users/{merchant.id}/disable", headers=admin_headers)

    resp = client.post(
        "/api/v1/auth/login",
        json={"account": merchant.account, "password": PASSWORD, "role": "merchant"},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_ACCOUNT_DISABLED"


def test_enabled_account_can_login_with_status_active(
    client, db_session, merchant, merchant_headers, admin_headers
) -> None:
    """恢复后能登录，status=active。"""
    client.post(f"/api/v1/admin/users/{merchant.id}/disable", headers=admin_headers)
    client.post(f"/api/v1/admin/users/{merchant.id}/enable", headers=admin_headers)

    resp = client.post(
        "/api/v1/auth/login",
        json={"account": merchant.account, "password": PASSWORD, "role": "merchant"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["user"]["status"] == "active"


def test_disabled_account_token_returns_403_not_401(
    client, db_session, merchant, merchant_headers, admin_headers
) -> None:
    assert client.get("/api/v1/auth/me", headers=merchant_headers).status_code == 200

    resp = client.post(f"/api/v1/admin/users/{merchant.id}/disable", headers=admin_headers)
    assert resp.status_code == 204

    after = client.get("/api/v1/auth/me", headers=merchant_headers)
    assert after.status_code == 403, after.text
    assert after.json()["code"] == "AUTH_ACCOUNT_DISABLED"


def test_disabled_account_hits_protected_endpoint_with_403(
    client, db_session, merchant, merchant_headers, admin_headers
) -> None:
    """受保护接口（非 /auth/me）同样是 403。"""
    client.post(f"/api/v1/admin/users/{merchant.id}/disable", headers=admin_headers)
    resp = client.get("/api/v1/orders", headers=merchant_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_ACCOUNT_DISABLED"


def test_password_change_token_returns_401(
    client, db_session, tenant, tenant_headers
) -> None:
    """改密使令牌失效走 401 AUTH_REQUIRED，与禁用区分开。"""
    changed = client.put(
        "/api/v1/auth/password",
        headers=tenant_headers,
        json={"old_password": PASSWORD, "new_password": "NewPassw0rd"},
    )
    assert changed.status_code == 204

    after = client.get("/api/v1/auth/me", headers=tenant_headers)
    assert after.status_code == 401
    assert after.json()["code"] == "AUTH_REQUIRED"


def test_logout_token_returns_401(
    client, db_session, tenant, tenant_headers
) -> None:
    assert client.post("/api/v1/auth/logout", headers=tenant_headers).status_code == 204
    after = client.get("/api/v1/auth/me", headers=tenant_headers)
    assert after.status_code == 401
    assert after.json()["code"] == "AUTH_REQUIRED"


def test_enable_after_disable_requires_relogin(
    client, db_session, merchant, merchant_headers, admin_headers
) -> None:
    """恢复后旧令牌仍不可用，重新登录拿新令牌才正常。"""
    client.post(f"/api/v1/admin/users/{merchant.id}/disable", headers=admin_headers)
    client.post(f"/api/v1/admin/users/{merchant.id}/enable", headers=admin_headers)

    # 旧令牌的 tv 已经加过，仍然失效（401，因为账号已恢复 active）
    stale = client.get("/api/v1/auth/me", headers=merchant_headers)
    assert stale.status_code == 401
    assert stale.json()["code"] == "AUTH_REQUIRED"

    fresh = client.post(
        "/api/v1/auth/login",
        json={"account": merchant.account, "password": PASSWORD, "role": "merchant"},
    )
    assert fresh.status_code == 200
    headers = {"Authorization": f"Bearer {fresh.json()['access_token']}"}
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
