"""世界账本状态段（编排器侧可复用 helper）。

与 `WorldInfoProvider`（`# 世界与时间`，只给日期/季节/时段）区分：
本 helper 读世界账本投影（心情/精力/需求/地点/行动/事由/下一步），
作为独立的 `# 她此刻的状态` 段注入单聊系统提示。

边界：
- 取数失败 / 无角色 / 无用户 → 返回空串（降级不阻断回复）；
- 文本预算由 `world.service.prompt_block` 钳到 ≤400 字；
- 纯只读，不写账本；写账本由回写链 `apply_user_message` 负责。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("orchestrator.world_context")


def world_state_block(user_id: Any, character_id: str) -> str:
    """返回世界账本状态段；不可用时返回空串。"""
    cid = str(character_id or "").strip()
    if user_id is None or not cid:
        return ""
    try:
        from world import service as ws

        block = str(ws.prompt_block(int(user_id), cid) or "").strip()
        return block[:400]
    except Exception as exc:  # noqa: BLE001 —— 世界段缺失不阻塞主链
        logger.debug("世界状态段取数失败（忽略）: %s", exc)
        return ""
