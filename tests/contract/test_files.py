"""M2 契约：上传与私有材料转发（02 第 3.3 节）。

上传落盘到临时 MEDIA_ROOT，不碰服务器真实媒体目录。
"""

from __future__ import annotations

import io

import pytest

pytestmark = [pytest.mark.db, pytest.mark.redis]

# 最小合法 PNG（1×1 像素）
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
    b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00"
    b"\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _upload(
    client,
    headers,
    *,
    filename="a.png",
    content=PNG,
    mime="image/png",
    kind="listing_image",
):
    return client.post(
        "/api/v1/files",
        headers=headers,
        files={"file": (filename, io.BytesIO(content), mime)},
        data={"type": kind},
    )


def test_upload_png_returns_key_and_url(
    client, db_session, merchant_headers, tmp_media_root
) -> None:
    resp = _upload(client, merchant_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"object_key", "url"}
    assert body["object_key"].startswith("listings/")
    assert body["object_key"].endswith(".png")
    assert body["url"].startswith("/media/listings/")


def test_upload_qualification_returns_private_url(
    client, db_session, merchant_headers, tmp_media_root
) -> None:
    resp = _upload(client, merchant_headers, kind="qualification")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["object_key"].startswith("qualifications/")
    assert body["url"].startswith("/api/v1/files/")


def test_upload_rejects_pdf(client, db_session, merchant_headers, tmp_media_root) -> None:
    resp = _upload(
        client, merchant_headers, filename="a.pdf", content=b"%PDF-1.4", mime="application/pdf"
    )
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"
    assert "file" in resp.json()["details"]["fields"]


def test_upload_rejects_oversize(client, db_session, merchant_headers, tmp_media_root) -> None:
    big = PNG + b"\x00" * (5 * 1024 * 1024 + 10)
    resp = _upload(client, merchant_headers, content=big)
    assert resp.status_code == 422
    assert "5MB" in resp.json()["details"]["fields"]["file"]


def test_upload_rejects_unknown_type(
    client, db_session, merchant_headers, tmp_media_root
) -> None:
    resp = _upload(client, merchant_headers, kind="avatar")
    assert resp.status_code == 422


def test_upload_requires_merchant(client, db_session, tenant_headers, tmp_media_root) -> None:
    resp = _upload(client, tenant_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == "AUTH_FORBIDDEN"


def test_upload_requires_login(client, tmp_media_root) -> None:
    resp = _upload(client, {})
    assert resp.status_code == 401


def test_owner_can_fetch_own_private_file(
    client, db_session, merchant_headers, tmp_media_root
) -> None:
    key = _upload(client, merchant_headers, kind="qualification").json()["object_key"]
    resp = client.get(f"/api/v1/files/{key}", headers=merchant_headers)
    assert resp.status_code == 200, resp.text
    assert resp.content == PNG
    assert resp.headers["Content-Disposition"].startswith("inline")
    assert "no-store" in resp.headers["Cache-Control"]


def test_other_merchant_gets_404_for_private_file(
    client, db_session, merchant_headers, other_merchant_headers, tmp_media_root
) -> None:
    key = _upload(client, merchant_headers, kind="qualification").json()["object_key"]
    resp = client.get(f"/api/v1/files/{key}", headers=other_merchant_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == "NOT_FOUND"


def test_missing_file_returns_404(client, db_session, merchant_headers, tmp_media_root) -> None:
    resp = client.get("/api/v1/files/qualifications/1/none.png", headers=merchant_headers)
    assert resp.status_code == 404
