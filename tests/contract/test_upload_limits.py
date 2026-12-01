"""契约变更：昵称 2–16 字、UPLOAD_LIMIT 与资质材料 5 张上限。"""

from __future__ import annotations

import io

import pytest
from app.core.errors import ErrorCode

pytestmark = [pytest.mark.db, pytest.mark.redis]

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
    b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00"
    b"\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _upload(client, headers, *, kind="qualification", name="a.png"):
    return client.post(
        "/api/v1/files",
        headers=headers,
        files={"file": (name, io.BytesIO(PNG), "image/png")},
        data={"type": kind},
    )


# ------------------------------------------------------------------ 昵称长度


def test_upload_limit_error_code_exists() -> None:
    assert ErrorCode.UPLOAD_LIMIT.value == "UPLOAD_LIMIT"
    from app.core.errors import ERROR_HTTP_STATUS

    assert ERROR_HTTP_STATUS[ErrorCode.UPLOAD_LIMIT] == 422


def test_listing_image_limit_code_removed() -> None:
    """旧错误码已改名，不再存在。"""
    assert not hasattr(ErrorCode, "LISTING_IMAGE_LIMIT")


@pytest.mark.parametrize("nickname", ["甲", "这个昵称实在是太长了" * 2])
def test_register_nickname_length(client, nickname) -> None:
    """1 字与超长昵称都返回 422。"""
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "account": "nicklen01",
            "password": "Passw0rd123",
            "role": "tenant",
            "nickname": nickname,
        },
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "VALIDATION_ERROR"


def test_register_nickname_boundaries(client) -> None:
    """2 字与 16 字都合法。"""
    ok2 = client.post(
        "/api/v1/auth/register",
        json={
            "account": "nickok02",
            "password": "Passw0rd123",
            "role": "tenant",
            "nickname": "两字",
        },
    )
    assert ok2.status_code == 201, ok2.text

    ok16 = client.post(
        "/api/v1/auth/register",
        json={
            "account": "nickok16",
            "password": "Passw0rd123",
            "role": "tenant",
            "nickname": "一二三四五六七八九十一二三四五六",
        },
    )
    assert ok16.status_code == 201, ok16.text
    assert len(ok16.json()["nickname"]) == 16


def test_patch_me_nickname_length(client, make_user, login) -> None:
    make_user("tenant", account="nickpatch")
    headers = login("nickpatch")

    short = client.patch("/api/v1/users/me", headers=headers, json={"nickname": "甲"})
    assert short.status_code == 422

    long = client.patch(
        "/api/v1/users/me", headers=headers, json={"nickname": "一二三四五六七八九十一二三四五六七"}
    )
    assert long.status_code == 422

    ok = client.patch("/api/v1/users/me", headers=headers, json={"nickname": "新昵称"})
    assert ok.status_code == 200
    assert ok.json()["nickname"] == "新昵称"


def test_random_nickname_within_16() -> None:
    from app.core.security import random_nickname

    for _ in range(50):
        name = random_nickname()
        assert 2 <= len(name) <= 16, name


# ------------------------------------------------------------------ 资质材料上限


def test_qualification_upload_up_to_five(
    client, db_session, merchant_headers, tmp_media_root
) -> None:
    for index in range(5):
        resp = _upload(client, merchant_headers, name=f"{index}.png")
        assert resp.status_code == 200, resp.text


def test_sixth_qualification_file_returns_upload_limit(
    client, db_session, merchant_headers, tmp_media_root
) -> None:
    for index in range(5):
        assert _upload(client, merchant_headers, name=f"{index}.png").status_code == 200

    sixth = _upload(client, merchant_headers, name="6.png")
    assert sixth.status_code == 422
    assert sixth.json()["code"] == "UPLOAD_LIMIT"


def test_listing_images_not_capped_at_five(
    client, db_session, merchant_headers, tmp_media_root
) -> None:
    """房源图不受 5 张限制，上限仍是建表时的 12 张。"""
    for index in range(6):
        resp = _upload(client, merchant_headers, kind="listing_image", name=f"{index}.png")
        assert resp.status_code == 200, resp.text


def test_listing_thirteenth_image_returns_upload_limit(
    client, db_session, merchant_headers, tmp_media_root
) -> None:
    from tests.factories import listing_payload

    keys = [
        _upload(client, merchant_headers, kind="listing_image", name=f"{i}.png").json()[
            "object_key"
        ]
        for i in range(12)
    ]
    ok = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload(images=keys)
    )
    assert ok.status_code == 201, ok.text

    too_many = client.post(
        "/api/v1/listings",
        headers=merchant_headers,
        json=listing_payload(images=[*keys, keys[0]]),
    )
    assert too_many.status_code == 422, too_many.text
    assert too_many.json()["code"] == "UPLOAD_LIMIT"
