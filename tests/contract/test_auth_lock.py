"""M1 锁定口径的两种解释各写一组，靠配置 `LOGIN_LOCK_AFTER` 切换。

- `immediately`：02 第 726 行口径，第 N 次错误当场 423。
- `next_attempt`：01 第 188 行与 03 第 92 行口径，前 N 次 401、第 N+1 次起 423。

契约最终定哪一版只需改 `Settings.LOGIN_LOCK_AFTER` 的默认值，代码与测试都不用动。
"""

from __future__ import annotations

import pytest
from app.core.config import settings

pytestmark = [pytest.mark.db, pytest.mark.redis]

PASSWORD = "Passw0rd123"
WRONG = "Wrong1234"


@pytest.fixture()
def lock_mode(request, monkeypatch):
    """把锁定口径临时改成参数指定的值。"""
    monkeypatch.setattr(settings, "LOGIN_LOCK_AFTER", request.param, raising=False)
    return request.param


@pytest.mark.parametrize("lock_mode", ["immediately"], indirect=True)
def test_immediately_locks_on_nth_failure(client, make_user, redis_clean, lock_mode) -> None:
    make_user("tenant", account="lockimm1")
    url = "/api/v1/auth/login"
    body = {"account": "lockimm1", "password": WRONG, "role": "tenant"}

    for _ in range(settings.LOGIN_MAX_FAIL - 1):
        assert client.post(url, json=body).status_code == 401

    nth = client.post(url, json=body)
    assert nth.status_code == 423
    assert nth.json()["code"] == "AUTH_LOCKED"


@pytest.mark.parametrize("lock_mode", ["next_attempt"], indirect=True)
def test_next_attempt_returns_401_first_then_423(
    client, make_user, redis_clean, lock_mode
) -> None:
    make_user("tenant", account="locknxt1")
    url = "/api/v1/auth/login"
    body = {"account": "locknxt1", "password": WRONG, "role": "tenant"}

    # 前 N 次都是 401
    for _ in range(settings.LOGIN_MAX_FAIL):
        resp = client.post(url, json=body)
        assert resp.status_code == 401, resp.text
        assert resp.json()["code"] == "AUTH_INVALID_CREDENTIAL"

    # 第 N+1 次起 423
    nth_plus_one = client.post(url, json=body)
    assert nth_plus_one.status_code == 423
    assert nth_plus_one.json()["code"] == "AUTH_LOCKED"

    # 锁定期内即使密码正确也拒绝
    correct = client.post(
        url, json={"account": "locknxt1", "password": PASSWORD, "role": "tenant"}
    )
    assert correct.status_code == 423
    assert correct.json()["details"]["retry_after"] > 0


def test_successful_login_resets_failure_counter(client, make_user, redis_clean) -> None:
    """密码正确登录后失败计数清零，不会因为历史失败次数被误锁。"""
    make_user("tenant", account="reset001")
    url = "/api/v1/auth/login"
    for _ in range(settings.LOGIN_MAX_FAIL - 1):
        client.post(url, json={"account": "reset001", "password": WRONG, "role": "tenant"})

    ok = client.post(url, json={"account": "reset001", "password": PASSWORD, "role": "tenant"})
    assert ok.status_code == 200

    # 清零后再错一次应是 401，而不是被补满而锁定
    again = client.post(url, json={"account": "reset001", "password": WRONG, "role": "tenant"})
    assert again.status_code == 401


def test_lock_is_per_account(client, make_user, redis_clean) -> None:
    """锁 A 不影响 B。"""
    make_user("tenant", account="locka001")
    make_user("tenant", account="lockb001")
    url = "/api/v1/auth/login"
    for _ in range(settings.LOGIN_MAX_FAIL):
        client.post(url, json={"account": "locka001", "password": WRONG, "role": "tenant"})

    assert client.post(
        url, json={"account": "locka001", "password": PASSWORD, "role": "tenant"}
    ).status_code == 423
    assert client.post(
        url, json={"account": "lockb001", "password": PASSWORD, "role": "tenant"}
    ).status_code == 200
