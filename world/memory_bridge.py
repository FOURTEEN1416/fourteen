"""世界域 → 既有记忆系统的桥接（情景记忆写入）。

纪律：
- 只复用既有记忆生产路径（编排器装配的 ShisiMemoryService → EpisodicMemory.store_episode），
  不自造新的记忆存储。
- 作用域严格 ``character:<user_id>:<character_id>``，跨用户、跨角色隔离。
- 后端不可用 / 入口签名不符 / 写入失败一律 return False，只记 debug 日志，
  绝不抛异常打断聊天主链。
- 记忆模块缺失时本模块仍可 import（ImportError 容错）。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("world.memory_bridge")

# 情景记忆写入阈值：salience ≥ 0.55 才落盘
SALIENCE_THRESHOLD = 0.55

try:  # 记忆包缺失时降级为不可用，模块本身仍可正常导入
    from shisi.memory.legacy.memory_pipeline import MemoryPipeline  # noqa: F401

    _MEMORY_BACKEND_AVAILABLE = True
except ImportError:  # pragma: no cover - 仅在记忆依赖缺失环境触发
    MemoryPipeline = None  # type: ignore[assignment]
    _MEMORY_BACKEND_AVAILABLE = False


def _field(event: Any, key: str, default: Any = None) -> Any:
    """兼容 WorldEvent 对象与 dict 两种事件形态取字段。"""
    if event is None:
        return default
    if isinstance(event, dict):
        return event.get(key, default)
    return getattr(event, key, default)


def _scope_key(user_id: int, character_id: str) -> str:
    """构造严格隔离的记忆作用域键。"""
    return f"character:{int(user_id)}:{str(character_id)}"


def _resolve_memory_service() -> Any | None:
    """从编排器装配的组件表里取既有记忆服务；取不到返回 None。"""
    if not _MEMORY_BACKEND_AVAILABLE:
        return None
    try:
        from api.deps import deps

        orch = getattr(deps, "orch", None)
        components = getattr(orch, "components", None)
        if isinstance(components, dict):
            return components.get("memory")
    except Exception:  # noqa: BLE001 - 解析失败按后端不可用处理
        logger.debug("memory bridge: 记忆服务解析失败", exc_info=True)
    return None


def _episode_summary(event: Any) -> str:
    action = str(_field(event, "action", "") or "").strip()
    cause = str(_field(event, "cause", "") or "").strip()
    effect = str(_field(event, "effect", "") or "").strip()
    return "；".join(part for part in (action, cause, effect) if part)


def _episode_messages(event: Any) -> list[dict[str, Any]]:
    """把一条世界事件折成情景记忆所需的消息行。"""
    action = str(_field(event, "action", "") or "").strip()
    cause = str(_field(event, "cause", "") or "").strip()
    effect = str(_field(event, "effect", "") or "").strip()
    loc = str(_field(event, "loc", "") or "").strip()
    detail = [part for part in (action, f"因：{cause}" if cause else "",
                                f"果：{effect}" if effect else "",
                                f"地点：{loc}" if loc else "") if part]
    return [{
        "role": "system",
        "content": "；".join(detail),
        "timestamp": _field(event, "ts", 0),
    }]


def write_event_memory(user_id: int, character_id: str, event: Any) -> bool:
    """把高 salient 事件写成一条情景记忆。

    :param user_id: 用户标识，参与作用域隔离
    :param character_id: 角色标识，参与作用域隔离
    :param event: 世界事件（WorldEvent 或 dict），读取 salience/action/cause/effect/loc/ts
    :return: 写入成功返回 True；阈值不足、后端不可用或写盘失败返回 False
    """
    try:
        if event is None:
            return False
        salience = float(_field(event, "salience", 0.0) or 0.0)
        if salience < SALIENCE_THRESHOLD:
            return False

        service = _resolve_memory_service()
        if service is None:
            logger.debug("memory bridge: 记忆服务不可用，跳过事件落盘")
            return False

        episodic = getattr(service, "episodic", None)
        store = getattr(episodic, "store_episode", None)
        if not callable(store):
            logger.debug("memory bridge: 情景记忆入口签名不符，跳过写入")
            return False

        scope = _scope_key(user_id, character_id)
        episode_id = store(
            messages=_episode_messages(event),
            summary=_episode_summary(event),
            importance=salience,
            session_id=scope,
            character_id=str(character_id),
        )
        return bool(episode_id)
    except Exception:  # noqa: BLE001 - 主链不得被记忆异常打断
        logger.debug("memory bridge: 写入情景记忆失败", exc_info=True)
        return False
