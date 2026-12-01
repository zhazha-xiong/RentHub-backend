"""M1 契约：认证与账号（02 第 3.1 节）。

需要真实 PostgreSQL 与 Redis（登录锁定与黑名单），本地 skip，服务器上执行。
"""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.db, pytest.mark.redis]

PASSWORD = "Passw0rd123"


# ------------------------------------------------------------------ 注册


def test_register_returns_201_with_four_fields(client) -> None:
    resp = client.post(
        "/api/v1/auth/register",
        json={"account": "tenant01", "password": PASSWORD, "role": "tenant"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert set(body) == {"id", "account", "role", "nickname"}
    assert body["account"] == "tenant01"
    assert body["role"] == "tenant"
    assert body["nickname"]  # 未传昵称时服务端随机生成


def test_register_duplicate_account_returns_409(client) -> None:
    payload = {"account": "dupuser", "password": PASSWORD, "role": "tenant"}
    assert client.post("/api/v1/auth/register", json=payload).status_code == 201
    second = client.post("/api/v1/auth/register", json=payload)
    assert second.status_code == 409
    assert second.json()["code"] == "AUTH_ACCOUNT_EXISTS"


@pytest.mark.parametrize(
    "payload",
    [
        {"account": "adminrole", "password": PASSWORD, "role": "admin"},
        {"account": "nopwdigit", "password": "onlyletters", "role": "tenant"},
        {"account": "short", "password": "Ab1", "role": "tenant"},
        {"account": "bad-name!", "password": PASSWORD, "role": "tenant"},
    ],
)
def test_register_rejects_invalid_input(client, payload) -> None:
    resp = client.post("/api/v1/auth/register", json=payload)
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"


def test_register_accepts_custom_nickname(client) -> None:
    resp = client.post(
        "/api/v1/auth/register",
        json={"account": "nickuser", "password": PASSWORD, "role": "tenant", "nickname": "小明"},
    )
    assert resp.status_code == 201
    assert resp.json()["nickname"] == "小明"


# ------------------------------------------------------------------ 登录


def test_login_success_returns_token_bundle(client, make_user) -> None:
    make_user("tenant", account="loginok")
    resp = client.post(
        "/api/v1/auth/login",
        json={"account": "loginok", "password": PASSWORD, "role": "tenant"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["expires_in"] == 1800
    assert body["access_token"] and body["refresh_token"]
    assert body["user"]["status"] == "active"
    assert body["user"]["role"] == "tenant"
    assert body["user"]["qualification_status"] is None  # 仅商家有值


def test_login_wrong_password_returns_401(client, make_user) -> None:
    make_user("tenant", account="wrongpw")
    resp = client.post(
        "/api/v1/auth/login",
        json={"account": "wrongpw", "password": "Wrong1234", "role": "tenant"},
    )
    assert resp.status_code == 401
    body = resp.json()
    assert body["code"] == "AUTH_INVALID_CREDENTIAL"
    assert "fields" not in body["details"]  # 不返回字段级提示


def test_login_role_mismatch_returns_403(client, make_user) -> None:
    make_user("merchant", account="merchantx")
    resp = client.post(
        "/api/v1/auth/login",
        json={"account": "merchantx", "password": PASSWORD, "role": "tenant"},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_ROLE_MISMATCH"


def test_login_unknown_account_returns_401_not_404(client) -> None:
    resp = client.post(
        "/api/v1/auth/login",
        json={"account": "ghost0001", "password": PASSWORD, "role": "tenant"},
    )
    assert resp.status_code == 401
    assert resp.json()["code"] == "AUTH_INVALID_CREDENTIAL"


def test_login_disabled_account_returns_403(client, make_user) -> None:
    make_user("tenant", account="disabled1", status="disabled")
    resp = client.post(
        "/api/v1/auth/login",
        json={"account": "disabled1", "password": PASSWORD, "role": "tenant"},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_ACCOUNT_DISABLED"


# ------------------------------------------------------------------ 登录失败锁定


def test_login_locks_after_five_failures(client, make_user, redis_clean) -> None:
    """连续 5 次错密后锁定：第 1-4 次 401，第 5 次即返回 423。"""
    make_user("tenant", account="lockme01")
    url = "/api/v1/auth/login"
    codes = []
    for _ in range(4):
        resp = client.post(
            url, json={"account": "lockme01", "password": "Wrong1234", "role": "tenant"}
        )
        codes.append(resp.status_code)
    assert codes == [401, 401, 401, 401]

    fifth = client.post(
        url, json={"account": "lockme01", "password": "Wrong1234", "role": "tenant"}
    )
    assert fifth.status_code == 423
    body = fifth.json()
    assert body["code"] == "AUTH_LOCKED"
    # 03 用例：第 5 次当场 423，且不签发令牌
    assert "access_token" not in body
    assert "refresh_token" not in body


def test_locked_account_rejects_correct_password(client, make_user, redis_clean) -> None:
    make_user("tenant", account="lockme02")
    url = "/api/v1/auth/login"
    for _ in range(5):
        client.post(url, json={"account": "lockme02", "password": "Wrong1234", "role": "tenant"})
    resp = client.post(url, json={"account": "lockme02", "password": PASSWORD, "role": "tenant"})
    assert resp.status_code == 423
    body = resp.json()
    assert body["code"] == "AUTH_LOCKED"
    assert body["details"]["retry_after"] > 0


# ------------------------------------------------------------------ 令牌


def test_me_without_token_returns_401(client) -> None:
    resp = client.get("/api/v1/auth/me")
    assert resp.status_code == 401
    assert resp.json()["code"] == "AUTH_REQUIRED"


def test_me_with_forged_token_returns_401(client, make_user) -> None:
    user = make_user("tenant", account="forged01")
    import jwt

    forged = jwt.encode(
        {
            "sub": str(user.id),
            "role": "tenant",
            "tv": 0,
            "jti": "x",
            "typ": "access",
            "iss": "renthub",
        },
        "wrong-secret-wrong-secret-wrong-secret",
        algorithm="HS256",
    )
    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {forged}"})
    assert resp.status_code == 401
    assert resp.json()["code"] == "AUTH_REQUIRED"


def test_me_returns_current_user(client, make_user, login) -> None:
    make_user("tenant", account="me000001")
    headers = login("me000001")
    resp = client.get("/api/v1/auth/me", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["account"] == "me000001"


def test_refresh_issues_new_access_token(client, make_user) -> None:
    user = make_user("tenant", account="refresh1")
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"account": "refresh1", "password": PASSWORD, "role": "tenant"},
    )
    refresh_token = login_resp.json()["refresh_token"]
    resp = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["expires_in"] == 1800
    assert set(body) == {"access_token", "refresh_token", "expires_in"}

    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["id"] == user.id


def test_refresh_token_is_single_use(client, make_user) -> None:
    make_user("tenant", account="refresh2")
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"account": "refresh2", "password": PASSWORD, "role": "tenant"},
    )
    refresh_token = login_resp.json()["refresh_token"]
    first = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert first.status_code == 200
    again = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert again.status_code == 401
    assert again.json()["code"] == "AUTH_REQUIRED"


def test_access_token_cannot_be_used_as_refresh(client, make_user) -> None:
    make_user("tenant", account="refresh3")
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"account": "refresh3", "password": PASSWORD, "role": "tenant"},
    )
    access = login_resp.json()["access_token"]
    resp = client.post("/api/v1/auth/refresh", json={"refresh_token": access})
    assert resp.status_code == 401


# ------------------------------------------------------------------ 资料与密码


def test_patch_me_updates_nickname(client, make_user, login) -> None:
    make_user("tenant", account="patch001")
    headers = login("patch001")
    resp = client.patch("/api/v1/users/me", headers=headers, json={"nickname": "新昵称"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["nickname"] == "新昵称"


@pytest.mark.parametrize(
    "payload",
    [
        {"nickname": "这个昵称实在是太长了" * 4},
        {"phone": "12345"},
    ],
)
def test_patch_me_rejects_invalid(client, make_user, login, payload) -> None:
    make_user("tenant", account="patch002")
    headers = login("patch002")
    resp = client.patch("/api/v1/users/me", headers=headers, json=payload)
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"


def test_patch_me_accepts_valid_phone(client, make_user, login) -> None:
    make_user("tenant", account="patch003")
    headers = login("patch003")
    resp = client.patch("/api/v1/users/me", headers=headers, json={"phone": "13800138000"})
    assert resp.status_code == 200
    assert resp.json()["phone"] == "13800138000"


def test_change_password_invalidates_old_token(client, make_user, login) -> None:
    make_user("tenant", account="chpw0001")
    headers = login("chpw0001")
    resp = client.put(
        "/api/v1/auth/password",
        headers=headers,
        json={"old_password": PASSWORD, "new_password": "NewPassw0rd"},
    )
    assert resp.status_code == 204, resp.text
    # 旧令牌立即失效
    after = client.get("/api/v1/auth/me", headers=headers)
    assert after.status_code == 401
    assert after.json()["code"] == "AUTH_REQUIRED"


def test_change_password_wrong_old_password_returns_401(client, make_user, login) -> None:
    make_user("tenant", account="chpw0002")
    headers = login("chpw0002")
    resp = client.put(
        "/api/v1/auth/password",
        headers=headers,
        json={"old_password": "Wrong1234", "new_password": "NewPassw0rd"},
    )
    assert resp.status_code == 401
    assert resp.json()["code"] == "AUTH_INVALID_CREDENTIAL"
    # 原密码仍然有效
    assert client.post(
        "/api/v1/auth/login",
        json={"account": "chpw0002", "password": PASSWORD, "role": "tenant"},
    ).status_code == 200


def test_change_password_validates_new_password(client, make_user, login) -> None:
    make_user("tenant", account="chpw0003")
    headers = login("chpw0003")
    resp = client.put(
        "/api/v1/auth/password",
        headers=headers,
        json={"old_password": PASSWORD, "new_password": "short"},
    )
    assert resp.status_code == 422


# ------------------------------------------------------------------ 登出


def test_logout_blacklists_token(client, make_user, login) -> None:
    make_user("tenant", account="logout01")
    headers = login("logout01")
    resp = client.post("/api/v1/auth/logout", headers=headers)
    assert resp.status_code == 204
    after = client.get("/api/v1/auth/me", headers=headers)
    assert after.status_code == 401
    assert after.json()["code"] == "AUTH_REQUIRED"


def test_logout_is_idempotent_for_token(client, make_user, login) -> None:
    make_user("tenant", account="logout02")
    headers = login("logout02")
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    second = client.post("/api/v1/auth/logout", headers=headers)
    assert second.status_code == 401  # 令牌已进黑名单


def test_relogin_after_logout_works(client, make_user, login) -> None:
    make_user("tenant", account="logout03")
    headers = login("logout03")
    client.post("/api/v1/auth/logout", headers=headers)
    fresh = login("logout03")
    assert client.get("/api/v1/auth/me", headers=fresh).status_code == 200


# ------------------------------------------------------------------ 令牌版本


def test_token_version_bump_invalidates_access(client, make_user, login, db_session) -> None:
    user = make_user("tenant", account="tvbump01")
    headers = login("tvbump01")
    user.token_version += 1
    db_session.flush()
    resp = client.get("/api/v1/auth/me", headers=headers)
    assert resp.status_code == 401
    assert resp.json()["code"] == "AUTH_REQUIRED"


def test_role_dependency_rejects_wrong_role() -> None:
    """require_role 的守门逻辑：角色不符抛 403 AUTH_FORBIDDEN（走统一处理器）。"""
    from types import SimpleNamespace

    from app.core.deps import require_role
    from app.core.errors import AppError

    checker = require_role("merchant")
    tenant = SimpleNamespace(role="tenant", id=1)
    with pytest.raises(AppError) as exc:
        checker(tenant)  # type: ignore[arg-type]
    assert exc.value.code.value == "AUTH_FORBIDDEN"
    assert exc.value.status_code == 403

    merchant = SimpleNamespace(role="merchant", id=2)
    assert checker(merchant) is merchant  # type: ignore[arg-type]
