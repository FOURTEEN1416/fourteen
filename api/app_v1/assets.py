"""角色素材静态 URL 拼装（P1-4）。

素材目录 `app/assets/characters/<alias>/<file>.jpg` 由 `app_factory` 挂到
`/static/characters`；本模块只负责按请求的 base_url 拼绝对 URL，不在任何地方
写死 host。`image_key` / `photo_key` 与素材文件名一一对应（调用方传不带后缀的 key）。
"""

from __future__ import annotations

from typing import Any

from utils.project_paths import project_path

# 角色 cid → 素材目录别名；内置 default 对应 shisi 素材包。
_ALIAS_BY_CID: dict[str, str] = {
    "default": "shisi",
    "alan": "alan",
    "xiaoman": "xiaoman",
}


def asset_alias(character_id: str | None) -> str:
    """cid 映射到素材目录别名；未知 cid 原样回落，空 cid 回落 shisi。"""
    cid = str(character_id or "").strip()
    return _ALIAS_BY_CID.get(cid, cid or "shisi")


def _base(request: Any) -> str:
    return str(request.base_url).rstrip("/")


def _url(request: Any, character_id: str, filename: str) -> str:
    return f"{_base(request)}/static/characters/{asset_alias(character_id)}/{filename}"


def media_url(request: Any, character_id: str, key: str | None) -> str | None:
    """image_key / photo_key → 绝对素材 URL；key 为空返回 None。

    2026-12-15：自定义角色没有自己的素材目录时，生活场景图回落到 shisi 素材包
    （life-* 是无脸通用场景，不再因为目录不存在而 404）。
    """
    if not key:
        return None
    alias = asset_alias(character_id)
    if not project_path("app", "assets", "characters", alias, f"{key}.jpg").is_file():
        alias = "shisi"
    return f"{_base(request)}/static/characters/{alias}/{key}.jpg"


def avatar_url(request: Any, character_id: str, avatar: str | None) -> str:
    """头像字段：已是绝对 URL 或根路径则原样保留；相对名或空串拼默认 avatar.jpg。

    2026-12-15：avatar.jpg 已替换为二次元插画；自定义角色没有独立素材目录时
    回落到 generic/avatar.jpg 通用二次元头像，避免返回 404。
    """
    avatar = str(avatar or "").strip()
    if avatar.startswith(("http://", "https://", "/")):
        return avatar
    alias = asset_alias(character_id)
    if not project_path("app", "assets", "characters", alias, "avatar.jpg").is_file():
        alias = "generic"
    return f"{_base(request)}/static/characters/{alias}/avatar.jpg"
