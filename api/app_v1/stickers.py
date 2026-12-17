"""内置表情包目录（契约 §2，唯一 owner）。

面板顺序即 `STICKERS` 顺序；App 端按同 id 内置本地图，失败回落 `url`。
"""

from __future__ import annotations

from typing import Any

STICKERS: list[dict[str, str]] = [
    {"id": "hug", "label": "抱抱", "emoji": "🤗"},
    {"id": "happy", "label": "开心", "emoji": "😄"},
    {"id": "love", "label": "想你", "emoji": "💕"},
    {"id": "shy", "label": "害羞", "emoji": "😳"},
    {"id": "angry", "label": "哼", "emoji": "😤"},
    {"id": "sad", "label": "委屈", "emoji": "🥺"},
    {"id": "night", "label": "晚安", "emoji": "🌙"},
    {"id": "eat", "label": "干饭", "emoji": "🍚"},
    {"id": "ok", "label": "收到", "emoji": "👌"},
    {"id": "cheer", "label": "加油", "emoji": "💪"},
]

_BY_ID: dict[str, dict[str, str]] = {s["id"]: s for s in STICKERS}


def get(sticker_id: str) -> dict[str, str] | None:
    """按 id 取目录项；不在目录内返回 None。"""
    return _BY_ID.get(str(sticker_id or ""))


def catalog(base_url: str) -> list[dict[str, Any]]:
    """返回带 url 的目录列表；`base_url` 形如 `http://host/`。"""
    base = str(base_url or "").rstrip("/") + "/"
    return [
        {
            "id": s["id"],
            "label": s["label"],
            "emoji": s["emoji"],
            "url": f"{base}static/stickers/{s['id']}.png",
        }
        for s in STICKERS
    ]
