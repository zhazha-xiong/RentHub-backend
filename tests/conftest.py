"""测试配置。

本机不装数据库与 Redis（团队约定：依赖全在服务器）：
- `tests/unit` 纯内存，本地即可跑；
- `tests/contract`、`tests/flows`、`tests/jobs` 需要真实 PostgreSQL 与 Redis，
  conftest 探测不可达时整组 skip，服务器上会自动全跑。
"""

from __future__ import annotations

import os
import socket
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlparse

import pytest

os.environ.setdefault("ENV", "test")

from app.core.config import settings


def _reachable(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _host_port(url: str) -> tuple[str, int]:
    parsed = urlparse(url)
    return parsed.hostname or "127.0.0.1", parsed.port or 0


@pytest.fixture(scope="session")
def test_database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("未配置 TEST_DATABASE_URL")
    host, port = _host_port(url)
    if not _reachable(host, port):
        pytest.skip(f"测试库不可达 {host}:{port}（本地不装数据库，请在服务器上跑）")
    return url


@pytest.fixture(scope="session")
def redis_ready() -> None:
    parsed = urlparse(settings.REDIS_URL)
    host, port = parsed.hostname or "127.0.0.1", parsed.port or 6379
    if not _reachable(host, port):
        pytest.skip(f"Redis 不可达 {host}:{port}（本地不装 Redis，请在服务器上跑）")


@pytest.fixture()
def redis_clean(redis_ready: None):
    """登录失败计数与令牌黑名单会在用例之间串味，相关的用例前后各清一次库。"""
    from app.core.cache import get_client

    client = get_client()
    client.flushdb()
    yield
    client.flushdb()


@pytest.fixture(scope="session")
def schema_ready(test_database_url: str) -> str:
    """测试库表结构由 Alembic 迁移负责，这里只确认迁移已执行过。"""
    from sqlalchemy import create_engine, text

    engine = create_engine(test_database_url, poolclass=None)
    try:
        with engine.connect() as conn:
            count = conn.execute(
                text(
                    "select count(*) from information_schema.tables "
                    "where table_schema = 'public' and table_name = 'users'"
                )
            ).scalar_one()
    finally:
        engine.dispose()
    if not count:
        pytest.skip("测试库未迁移：先在服务器执行 alembic upgrade head")
    return test_database_url


@pytest.fixture()
def db_session(schema_ready: str) -> Iterator:
    """每个用例一个外层事务，用例结束整体回滚。

    service 层调用 `commit()` 时落在嵌套事务（SAVEPOINT）上，不会真正提交，
    用例之间互不影响；SAVEPOINT 在每次结束后自动重开。
    """
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session, sessionmaker

    engine = create_engine(schema_ready, poolclass=None)
    connection = engine.connect()
    outer = connection.begin()
    session = sessionmaker(bind=connection, autoflush=False, expire_on_commit=False)()
    session.begin_nested()

    def _after_transaction_end(sess: Session, transaction: object) -> None:
        nested = getattr(transaction, "nested", False)
        if not nested:
            return
        parent = getattr(transaction, "_parent", None)
        if parent is not None and not getattr(parent, "nested", False):
            parent_ = getattr(transaction, "_parent", None)
            if parent_ is not None and parent_.is_active:
                session.begin_nested()

    event.listen(session, "after_transaction_end", _after_transaction_end)
    try:
        yield session
    finally:
        event.remove(session, "after_transaction_end", _after_transaction_end)
        session.close()
        outer.rollback()
        connection.close()
        engine.dispose()


@pytest.fixture()
def client(db_session) -> Iterator:
    """直连 ASGI 的 TestClient，数据库依赖换成用例内的事务会话。"""
    from app.core.db import get_db
    from app.main import app
    from fastapi.testclient import TestClient

    def _override() -> Iterator:
        yield db_session

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def tmp_media_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "media"
    monkeypatch.setattr(settings, "MEDIA_ROOT", str(root), raising=False)
    return root


@pytest.fixture()
def make_user(db_session):
    """造账号，统一密码 Passw0rd123。"""

    def _make(
        role: str = "tenant",
        *,
        account: str | None = None,
        password: str = "Passw0rd123",
        status: str = "active",
        nickname: str | None = None,
    ):
        from app.core.security import hash_password
        from app.models.user import User

        _make.counter = getattr(_make, "counter", 0) + 1
        user = User(
            account=account or f"{role}{_make.counter:04d}",
            password_hash=hash_password(password),
            role=role,
            nickname=nickname or f"{role}-{_make.counter}",
            status=status,
        )
        db_session.add(user)
        db_session.flush()
        return user

    return _make


@pytest.fixture()
def login(client):
    """登录拿 Authorization 头。"""

    def _login(account: str, password: str = "Passw0rd123", role: str = "tenant") -> dict[str, str]:
        resp = client.post(
            "/api/v1/auth/login",
            json={"account": account, "password": password, "role": role},
        )
        assert resp.status_code == 200, resp.text
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    return _login


# ------------------------------------------------------------------ M2 起：房源的常用角色与数据


def grant_approved(db, user_id: int) -> None:
    """直接给商家落一条 approved 资质，供不关心审核流程的用例造前置状态。"""
    from app.models.qualification import MerchantQualification

    record = MerchantQualification(
        user_id=user_id,
        legal_name="测试主体名称",
        status="approved",
    )
    db.add(record)
    db.flush()


@pytest.fixture()
def merchant(make_user, db_session):
    """默认商家：资质已通过。

    房源新建、上架、接单都过资质闸门，绝大多数用例需要一个能正常经营的商家；
    要测未审资质的异常路径请用 `unverified_merchant`。
    """
    user = make_user("merchant")
    grant_approved(db_session, user.id)
    return user


@pytest.fixture()
def unverified_merchant(make_user):
    """未提交资质的商家，用于资质闸门的拒绝路径。"""
    return make_user("merchant")


@pytest.fixture()
def tenant(make_user):
    return make_user("tenant")


@pytest.fixture()
def admin(make_user):
    return make_user("admin")


def _headers_for(client, user) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"account": user.account, "password": "Passw0rd123", "role": user.role},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture()
def merchant_headers(client, merchant, redis_ready) -> dict[str, str]:
    return _headers_for(client, merchant)


@pytest.fixture()
def unverified_headers(client, unverified_merchant, redis_ready) -> dict[str, str]:
    """未提交资质的商家令牌。"""
    return _headers_for(client, unverified_merchant)


@pytest.fixture()
def other_merchant(make_user, db_session):
    """另一家已通过资质的商家，用于跨商家越权测试。"""
    user = make_user("merchant")
    grant_approved(db_session, user.id)
    return user


@pytest.fixture()
def other_merchant_headers(client, other_merchant, redis_ready) -> dict[str, str]:
    return _headers_for(client, other_merchant)


@pytest.fixture()
def tenant_headers(client, tenant, redis_ready) -> dict[str, str]:
    return _headers_for(client, tenant)


@pytest.fixture()
def admin_headers(client, admin, redis_ready) -> dict[str, str]:
    return _headers_for(client, admin)


@pytest.fixture()
def published(db_session, merchant):
    """一套已上架的房源。"""
    from tests.factories import make_listing

    return make_listing(db_session, merchant.id, status="online")


@pytest.fixture()
def locked_listing(db_session, merchant):
    from tests.factories import make_listing

    return make_listing(db_session, merchant.id, status="locked")


@pytest.fixture()
def all_status_listings(db_session, merchant):
    from tests.factories import make_listing

    return {
        status: make_listing(db_session, merchant.id, status=status, title=f"{status} 房源")
        for status in ("draft", "online", "locked", "rented", "offline")
    }
