"""上传接口的出入参（02 第 3.3 节）。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class UploadResp(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    object_key: str
    url: str
