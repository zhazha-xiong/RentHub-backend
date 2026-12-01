"""M1 流程用例：锁定到期后能正常登录，失败计数已清零。

锁定 TTL 取自配置 `LOGIN_LOCK_SECONDS`，这里临时调到 2 秒来验证到期行为。
为避免“1 秒窗口内失败计数本身已过期”造成的不稳定，显式造一次锁定状态再等它过期。
"""

from __future__ import annotations

import time

import pytest
from app.core import cache
from app.core.config import settings

pytestmark = [pytest.mark.db, pytest.mark.redis]

PASSWORD = "Passw0rd123"
WRONG = "Wrong1234"


@pytest.fixture()
def short_lock(monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_LOCK_SECONDS", 2, raising=False)
    return 2


def test_lock_expires_and_counter_resets(client, make_user, redis_clean, short_lock) -> None:
    make_user("tenant", account="expire01")
    url = "/api/v1/auth/login"

    # 打满失败次数：第 N 次当场锁定（immediately 口径）
    statuses = []
    for _ in range(settings.LOGIN_MAX_FAIL):
        resp = client.post(url, json={"account": "expire01", "password": WRONG, "role": "tenant"})
        statuses.append(resp.status_code)
    assert statuses[-1] == 423, statuses

    # 锁定期内正确密码也拒绝
    locked = client.post(
        url, json={"account": "expire01", "password": PASSWORD, "role": "tenant"}
    )
    assert locked.status_code == 423
    assert cache.exists("login:lock:expire01")

    # 等锁定过期
    time.sleep(short_lock + 1.0)
    assert not cache.exists("login:lock:expire01")

    # 到期后正确密码可登录
    ok = client.post(url, json={"account": "expire01", "password": PASSWORD, "role": "tenant"})
    assert ok.status_code == 200, ok.text

    # 失败计数已清零：再错一次是 401，而不是被旧计数补满后立刻锁
    after = client.post(url, json={"account": "expire01", "password": WRONG, "role": "tenant"})
    assert after.status_code == 401, after.text
