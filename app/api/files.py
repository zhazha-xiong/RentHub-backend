"""上传与私有文件转发（02 第 3.3 节）。

- `POST /files`：只收商家，jpg/png，单张 ≤5MB，按用途落 `listings/` 或 `qualifications/`。
- `GET /files/{key}`：本人或管理员；商家只能取自己上传的材料，越权与不存在统一 404。
"""

from __future__ import annotations

from fastapi import APIRouter, File, Form, Response, UploadFile, status

from app.core.deps import CurrentUser, DbDep
from app.core.errors import AppError, ErrorCode
from app.core.storage import (
    build_object_key,
    content_type,
    count_objects,
    open_path,
    private_url,
    public_url,
    put,
)
from app.schemas.files import UploadResp

router = APIRouter(prefix="/files", tags=["files"])

_ALLOWED = {"image/jpeg": ".jpg", "image/png": ".png"}
_UPLOAD_TYPES = {"listing_image": "listings", "qualification": "qualifications"}

#: 资质材料每份最多 5 张（02 第 3.3 节）
QUALIFICATION_FILE_LIMIT = 5


@router.post("", response_model=UploadResp, summary="上传图片（仅商家）")
async def upload(
    user: CurrentUser,
    file: UploadFile = File(...),
    type: str = Form(...),
    max_bytes: int = 5 * 1024 * 1024,
) -> UploadResp:
    if getattr(user, "role", None) != "merchant":
        raise AppError(ErrorCode.AUTH_FORBIDDEN, "该操作仅限商家")

    scope = _UPLOAD_TYPES.get(type)
    if scope is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "参数校验失败",
            {"fields": {"type": "只能是 listing_image 或 qualification"}},
        )

    user_id = int(user.id)  # type: ignore[attr-defined]
    # 资质材料有张数上限；房源图只受建表时的 12 张约束（写入房源时校验）
    if type == "qualification":
        existing = count_objects("qualifications", user_id)
        if existing + 1 > QUALIFICATION_FILE_LIMIT:
            raise AppError(
                ErrorCode.UPLOAD_LIMIT,
                f"资质材料最多 {QUALIFICATION_FILE_LIMIT} 张",
                {"limit": QUALIFICATION_FILE_LIMIT, "existing": existing},
            )

    content_type_raw = (file.content_type or "").lower()
    suffix = _ALLOWED.get(content_type_raw)
    if suffix is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "参数校验失败",
            {"fields": {"file": "只支持 jpg 或 png"}},
        )

    data = await file.read()
    if len(data) > max_bytes:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "参数校验失败",
            {"fields": {"file": "单张不超过 5MB"}},
        )
    if not data:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "参数校验失败", {"fields": {"file": "文件为空"}}
        )

    object_key = build_object_key(scope, user.id, suffix)  # type: ignore[attr-defined]
    put(object_key, data)

    url = public_url(object_key) if type == "listing_image" else private_url(object_key, user.id)  # type: ignore[attr-defined]
    return UploadResp(object_key=object_key, url=url or "")


@router.get("/{key:path}", summary="取私有材料（本人或管理员）")
def get_file(key: str, db: DbDep, user: CurrentUser) -> Response:
    owner = _owner_of(key)
    role = getattr(user, "role", None)
    user_id = getattr(user, "id", None)
    if role != "admin" and owner is not None and owner != user_id:
        # 越权与不存在统一 404，避免探测
        raise AppError(ErrorCode.NOT_FOUND, "文件不存在")
    if owner is None and role != "admin":
        raise AppError(ErrorCode.NOT_FOUND, "文件不存在")

    try:
        path = open_path(key)
    except (FileNotFoundError, ValueError) as exc:
        raise AppError(ErrorCode.NOT_FOUND, "文件不存在") from exc

    body = path.read_bytes()
    filename = path.name
    return Response(
        content=body,
        media_type=content_type(key),
        headers={
            "Content-Disposition": f'inline; filename="{filename}"',
            "Cache-Control": "private, no-store",
        },
        status_code=status.HTTP_200_OK,
    )


def _owner_of(object_key: str) -> int | None:
    """存储键形如 `qualifications/{owner_id}/{name}`，第二段即归属人。"""
    parts = object_key.split("/")
    if len(parts) < 2:
        return None
    try:
        return int(parts[1])
    except ValueError:
        return None
