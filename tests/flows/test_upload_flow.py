"""M2 流程：上传两张图 → 写房源 → 详情返回两张且第一张为封面。"""

from __future__ import annotations

import io

import pytest

from tests.factories import listing_payload

pytestmark = [pytest.mark.db, pytest.mark.redis]

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
    b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00"
    b"\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _upload(client, headers, name: str) -> str:
    resp = client.post(
        "/api/v1/files",
        headers=headers,
        files={"file": (name, io.BytesIO(PNG), "image/png")},
        data={"type": "listing_image"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["object_key"]


def test_upload_two_then_create_listing(
    client, db_session, merchant_headers, tmp_media_root
) -> None:
    first = _upload(client, merchant_headers, "first.png")
    second = _upload(client, merchant_headers, "second.png")
    assert first != second

    created = client.post(
        "/api/v1/listings",
        headers=merchant_headers,
        json=listing_payload(images=[first, second]),
    )
    assert created.status_code == 201, created.text
    listing_id = created.json()["id"]

    detail = client.get(f"/api/v1/listings/{listing_id}", headers=merchant_headers).json()
    assert len(detail["images"]) == 2
    assert detail["images"][0].endswith(first)
    assert detail["cover"] == detail["images"][0]


def test_thirteenth_image_rejected_by_listing_write(
    client, db_session, merchant_headers, tmp_media_root
) -> None:
    keys = [_upload(client, merchant_headers, f"{index}.png") for index in range(12)]
    ok = client.post(
        "/api/v1/listings", headers=merchant_headers, json=listing_payload(images=keys)
    )
    assert ok.status_code == 201, ok.text

    too_many = client.post(
        "/api/v1/listings",
        headers=merchant_headers,
        json=listing_payload(images=[*keys, keys[0]]),
    )
    assert too_many.status_code == 422
    assert too_many.json()["code"] == "VALIDATION_ERROR"
