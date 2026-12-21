"""媒体上传 / 读取 / 表情包目录（契约 §2）。

- `POST /media/upload`：require_consent；解码后大小上限 image/voice 5MiB、video 12MiB。
- `GET /media/{media_id}`：current_user；按 user_id 校验归属，非本人 / 不存在统一 404。
- `GET /stickers`：current_user；返回内置目录（顺序即面板顺序）。
"""

from __future__ import annotations

import base64
import binascii
import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from agent_runtime import file_parser
from api.app_v1 import deps, stickers, threads
from api.app_v1.contracts import ERR_INPUT, AppError, MediaUploadBody
from api.database import User

logger = logging.getLogger("api.app_v1.routes_media")

router = APIRouter(tags=["app-v1"])

# 解码后字节上限（MiB）。
_LIMITS: dict[str, int] = {
    "image": 5 * 1024 * 1024,
    "voice": 5 * 1024 * 1024,
    "video": 12 * 1024 * 1024,
    "file": 12 * 1024 * 1024,
}
_MIME_PREFIX: dict[str, str] = {
    "image": "image/",
    "voice": "audio/",
    "video": "video/",
}


def _reject(detail: str) -> AppError:
    return AppError(ERR_INPUT, detail, retryable=False)


@router.post("/media/upload")
async def upload_media(
    body: MediaUploadBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, object]:
    mime = str(body.mime or "").strip()
    if body.kind != "file":
        if not mime.startswith(_MIME_PREFIX[body.kind]):
            raise _reject("媒体类型不支持")
    else:
        # 聊天文档：按扩展名 / mime 双重放行，拒绝可执行 / 二进制；存原始字节。
        filename = str(body.filename or "").strip()
        if not file_parser.allowed_file(filename, mime):
            raise _reject("文件类型不支持")
    try:
        data = base64.b64decode(body.data_base64, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise _reject("媒体数据无法解码") from exc
    if not data:
        raise _reject("媒体数据为空")
    limit = _LIMITS[body.kind]
    if len(data) > limit:
        raise _reject("媒体文件过大")
    return threads.save_media(
        int(user.id),
        body.kind,
        mime,
        data,
        duration_ms=int(body.duration_ms or 0),
        filename=str(body.filename or "").strip(),
    )


@router.get("/media/{media_id}")
async def read_media(
    media_id: str,
    user: User = Depends(deps.current_user),
) -> Response:
    row = threads.get_media(int(user.id), media_id)
    if row is None:
        # 不存在 / 非本人：同一信封，不泄露是否存在。
        raise AppError(ERR_INPUT, "没找到这条媒体", retryable=False, status_code=404)
    return Response(
        content=row["data"],
        media_type=row["mime"],
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/stickers")
async def list_stickers(
    request: Request,
    user: User = Depends(deps.current_user),
) -> dict[str, object]:
    return {"items": stickers.catalog(str(request.base_url))}
