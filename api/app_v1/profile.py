"""账号级用户画像（App 与 Web 共用一份真相）。

1.2.0 的问题
------------
「我的自我介绍」存在 `shisi.agent_plane` 的 channel 级画像里，键是
`33:<wxid>`（微信绑定后才有）或 `33:app:<random>`（App 每轮换一次）。
于是：App 里根本没有入口；Web 里没绑微信就 409；就算写了，Web 写的是
`33:<wxid>`、App 聊的是 `33:app:<random>`，两边永远对不上——
用户填了「我是谁」，角色不知道。

本模块的做法
------------
* **账号级唯一**：主键是 `user_id`，不挂在 channel session 上；
* `get` 在账号级为空时，从旧的 channel 级画像**幂等**迁移一次（不丢数据）；
* `put` 同时把 self_intro 回写到 channel 级画像（若已绑定微信），
  这样 Web 的「我的介绍」页读到的是同一份内容，而不是两套；
* `prompt_block(user_id)` 产出注入 system prompt 的固定段落，
  单聊与多人共用同一个块（挂在 `context.realtime_context` 的注入点上）。
"""

from __future__ import annotations

import logging
import time
from typing import Any

from api.app_v1 import threads

logger = logging.getLogger("api.app_v1.profile")

# 账号级画像的字段（与 DTO UserProfile 一一对应，顺序即前端表单顺序）
FIELDS: tuple[str, ...] = (
    "self_intro",
    "nickname",
    "city",
    "occupation",
    "rhythm",
    "preferences",
    "boundaries",
    "important_people",
    "recent",
)

# 单字段长度上限（和 contracts.ProfileBody 保持一致）
MAX_FIELD = 600

_LABELS: dict[str, str] = {
    "nickname": "希望被称呼",
    "city": "常驻地",
    "occupation": "身份/近况",
    "rhythm": "作息",
    "preferences": "偏好",
    "boundaries": "边界（不要碰的话题）",
    "important_people": "重要的人",
    "recent": "最近在忙的事",
}


def empty() -> dict[str, Any]:
    data: dict[str, Any] = {name: "" for name in FIELDS}
    data["updated_at"] = 0
    return data


def get(user_id: int) -> dict[str, Any]:
    """读账号级画像；空则返回全空结构（不返回 None，前端不用判空）。"""
    with threads._connect() as conn:  # noqa: SLF001 —— 同包内共享连接工厂
        row = conn.execute(
            "SELECT * FROM app_user_profile WHERE user_id=?", (int(user_id),)
        ).fetchone()
    if row is None:
        return empty()
    data = empty()
    for name in FIELDS:
        data[name] = str(row[name] or "")
    data["updated_at"] = int(row["updated_at"] or 0)
    return data


def is_empty(data: dict[str, Any] | None) -> bool:
    return not any(str((data or {}).get(name) or "").strip() for name in FIELDS)


def put(user_id: int, patch: dict[str, Any]) -> dict[str, Any]:
    """写账号级画像（局部更新：只覆盖传入且非 None 的字段）。"""
    current = get(user_id)
    merged = dict(current)
    for name in FIELDS:
        if name in patch and patch[name] is not None:
            merged[name] = str(patch[name] or "").strip()[:MAX_FIELD]
    now = int(time.time())
    with threads._connect() as conn:  # noqa: SLF001
        conn.execute(
            "INSERT INTO app_user_profile(user_id,self_intro,nickname,city,occupation,"
            "rhythm,preferences,boundaries,important_people,recent,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "self_intro=excluded.self_intro, nickname=excluded.nickname, city=excluded.city, "
            "occupation=excluded.occupation, rhythm=excluded.rhythm, "
            "preferences=excluded.preferences, boundaries=excluded.boundaries, "
            "important_people=excluded.important_people, recent=excluded.recent, "
            "updated_at=excluded.updated_at",
            (
                int(user_id),
                merged["self_intro"],
                merged["nickname"],
                merged["city"],
                merged["occupation"],
                merged["rhythm"],
                merged["preferences"],
                merged["boundaries"],
                merged["important_people"],
                merged["recent"],
                now,
            ),
        )
    merged["updated_at"] = now
    return merged


# ── 旧数据迁移 ────────────────────────────────────────


async def migrate_from_channel(user_id: int, db: Any) -> dict[str, Any]:
    """把旧的 channel 级 self_intro 合并进账号级；幂等，只填空白字段。"""
    current = get(user_id)
    if not is_empty(current):
        return current
    try:
        from api.routers.training_routes import _user_session_key_for

        key = await _user_session_key_for(int(user_id), db)
    except Exception:  # noqa: BLE001
        logger.debug("解析微信会话键失败，跳过画像迁移", exc_info=True)
        return current
    if not key:
        return current
    try:
        from shisi.agent_plane.runtime import project_profile_for

        projection = project_profile_for(key) or {}
    except Exception:  # noqa: BLE001
        logger.debug("读取 channel 级画像失败，跳过迁移", exc_info=True)
        return current
    patch: dict[str, Any] = {}
    if projection.get("self_intro"):
        patch["self_intro"] = projection["self_intro"]
    if projection.get("nickname"):
        patch["nickname"] = projection["nickname"]
    if projection.get("occupation"):
        patch["occupation"] = projection["occupation"]
    if projection.get("location"):
        patch["city"] = projection["location"]
    if not patch:
        return current
    logger.info("画像迁移：channel→账号级 user=%s fields=%s", user_id, list(patch))
    return put(user_id, patch)


def _mirror_to_channel(user_id: int, self_intro: str) -> None:
    """把 self_intro 回写 channel 级画像，让 Web 与 App 显示同一份。"""
    try:
        import asyncio

        from api.database import SessionLocal
        from api.routers.training_routes import _user_session_key_for

        async def _run() -> None:
            async with SessionLocal() as db:
                key = await _user_session_key_for(int(user_id), db)
            if not key:
                return
            from shisi.agent_plane.profile_projection import write_profile_event
            from shisi.agent_plane.runtime import get_ledger, materialize_profile_cache

            projection = write_profile_event(
                get_ledger(),
                session_key=key,
                payload={"self_intro": self_intro},
                correct=True,
                actor="user",
            )
            materialize_profile_cache(key, projection)

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(_run())
        else:
            loop.create_task(_run())
    except Exception:  # noqa: BLE001 —— 回写失败不影响账号级已保存的事实
        logger.debug("self_intro 回写 channel 级失败（忽略）", exc_info=True)


def save(user_id: int, patch: dict[str, Any]) -> dict[str, Any]:
    """对外的保存入口：写账号级 + 尽力镜像到 channel 级。"""
    data = put(user_id, patch)
    if "self_intro" in patch:
        _mirror_to_channel(user_id, data["self_intro"])
    return data


# ── Prompt 注入 ───────────────────────────────────────


def prompt_block(user_id: int | str | None) -> str:
    """产出注入 system prompt 的画像段落；全空返回空串（不写「无」）。"""
    if user_id is None:
        return ""
    try:
        data = get(int(user_id))
    except Exception:  # noqa: BLE001
        logger.debug("读取账号级画像失败（降级为空块）", exc_info=True)
        return ""
    if is_empty(data):
        return ""
    lines: list[str] = ["# 用户画像（账号级，稳定事实；本段未写的信息不得编造）"]
    if data["self_intro"]:
        lines.append(f"- 用户自述（本人填写，优先采信）：{data['self_intro']}")
    for name, label in _LABELS.items():
        value = str(data.get(name) or "").strip()
        if value:
            lines.append(f"- {label}：{value}")
    lines.append(
        "- 硬约束：以上是用户本人写的，不是推测；用户当场更正时以当场为准。"
        "不要在回复里复述这份画像，也不要说「根据你的资料」。"
    )
    return "\n".join(lines)
