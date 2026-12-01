"""媒体文件落盘与签名 URL。

公开文件（房源图、头像）由反向代理直出 `MEDIA_PUBLIC_PREFIX` 下的路径；
私有材料（资质）只给带签名与过期时间的 URL，经应用鉴权后转发。
存储键形如 `listings/12/9f3a1c.jpg`，一律相对 `MEDIA_ROOT`。
"""

from __future__ import annotations

import hashlib
import hmac
import mimetypes
import secrets
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings

_ALLOWED_SUFFIX = {".jpg", ".jpeg", ".png"}
_ALLOWED_SCOPE = {"listings", "qualifications", "avatars"}


@dataclass(frozen=True)
class StoredFile:
    object_key: str
    size: int
    suffix: str


def media_root() -> Path:
    root = Path(settings.MEDIA_ROOT).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _abs_path(object_key: str) -> Path:
    """存储键必须是相对路径且不越界，防止 `../` 穿越。"""
    if object_key.startswith("/") or ".." in Path(object_key).parts:
        raise ValueError("非法存储键")
    root = media_root()
    path = (root / object_key).resolve()
    if not str(path).startswith(str(root)):
        raise ValueError("非法存储键")
    return path


def build_object_key(scope: str, owner_id: int, suffix: str) -> str:
    if scope not in _ALLOWED_SCOPE:
        raise ValueError(f"未知的存储分区：{scope}")
    suffix = suffix.lower()
    if suffix == ".jpeg":
        suffix = ".jpg"
    if suffix not in _ALLOWED_SUFFIX:
        raise ValueError("只支持 jpg/png")
    name = f"{uuid.uuid4().hex[:12]}{secrets.token_hex(2)}{suffix}"
    return f"{scope}/{owner_id}/{name}"


def put(object_key: str, data: bytes) -> StoredFile:
    path = _abs_path(object_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)
    return StoredFile(object_key=object_key, size=len(data), suffix=path.suffix)


def read(object_key: str) -> bytes:
    return _abs_path(object_key).read_bytes()


def open_path(object_key: str) -> Path:
    path = _abs_path(object_key)
    if not path.is_file():
        raise FileNotFoundError(object_key)
    return path


def exists(object_key: str) -> bool:
    try:
        return _abs_path(object_key).is_file()
    except ValueError:
        return False


def delete(object_key: str) -> bool:
    try:
        path = _abs_path(object_key)
    except ValueError:
        return False
    if path.is_file():
        path.unlink()
        return True
    return False


def content_type(object_key: str) -> str:
    guessed, _ = mimetypes.guess_type(object_key)
    return guessed or "application/octet-stream"


def count_objects(scope: str, owner_id: int) -> int:
    """统计某人在某个分区下已落盘的文件数，用于数量上限校验。"""
    if scope not in _ALLOWED_SCOPE:
        raise ValueError(f"未知的存储分区：{scope}")
    directory = media_root() / scope / str(owner_id)
    if not directory.is_dir():
        return 0
    return sum(1 for path in directory.iterdir() if path.is_file() and path.suffix != ".part")


def public_url(object_key: str | None) -> str | None:
    if not object_key:
        return None
    return f"{settings.MEDIA_PUBLIC_PREFIX.rstrip('/')}/{object_key.lstrip('/')}"


def _sign(object_key: str, expires_at: int, owner_id: int) -> str:
    msg = f"{object_key}|{expires_at}|{owner_id}".encode()
    return hmac.new(settings.MEDIA_SIGN_SECRET.encode(), msg, hashlib.sha256).hexdigest()[:32]


def private_url(object_key: str, owner_id: int, ttl: int | None = None) -> str:
    ttl = settings.MEDIA_URL_TTL if ttl is None else ttl
    expires_at = int(time.time()) + ttl
    sig = _sign(object_key, expires_at, owner_id)
    key = object_key.lstrip("/")
    return f"/api/v1/files/{key}?exp={expires_at}&sig={sig}"


def verify_private_url(object_key: str, owner_id: int, exp: int, sig: str) -> bool:
    if exp < int(time.time()):
        return False
    expected = _sign(object_key, exp, owner_id)
    return hmac.compare_digest(expected, sig)
