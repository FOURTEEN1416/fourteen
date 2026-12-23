"""敏感工具确认 / 客户端回执的续写服务（路由层唯一入口）。

职责边界：
- 按 ``user_id`` 归属读取挂起；跨用户 / 不存在 / 已过期一律按不可见处理；
- resolve 前做原子认领（CAS），重复 resolve 不会二次执行副作用；
- 认领成功后交 :mod:`agent_runtime.turn_runner` 把工具结果 / 拒绝上下文
  回灌同一角色 LLM，产出最终自然回复；
- 本模块不直接碰 HTTP 信封，错误以专属异常抛出，由路由层映射状态码。
"""

from __future__ import annotations

import time
from typing import Any

from agent_runtime import store, turn_runner


class ConfirmationNotFoundError(LookupError):
    """挂起不存在、归属不符或已过期（不向调用方泄露存在性）。"""


class ConfirmationAlreadyResolvedError(LookupError):
    """挂起已被处理过（完成 / 拒绝 / 取消），重复提交不再次执行。"""


def get_confirm(confirm_id: str, user_id: int) -> dict[str, Any] | None:
    """按 owner 读取待确认记录；不可见返回 ``None``。"""
    return store.get_pending(confirm_id, user_id)


def list_active(user_id: int, session_id: str | None = None) -> list[dict[str, Any]]:
    """刷新 / 换设备后可拉取的活跃确认列表。"""
    return store.list_active_confirms(user_id, session_id)


def _project(record: dict[str, Any]) -> dict[str, Any]:
    """把挂起记录投影成 App 确认卡所需的人话字段。"""
    return {
        "id": record["id"],
        "label": turn_runner.confirm_label(record["tool"]),
        "detail": turn_runner.confirm_detail(record["tool"], record.get("args") or {}),
        "tool": record["tool"],
        "kind": record.get("kind") or "server",
        "expires_in": max(0, int(record["expires_at"] - time.time())),
    }


def active_confirms_payload(
    user_id: int, session_id: str | None = None
) -> dict[str, Any]:
    items = [_project(r) for r in list_active(user_id, session_id)]
    return {"items": items}


async def resolve(
    confirm_id: str,
    user_id: int,
    *,
    approved: bool,
) -> tuple[turn_runner.TurnOutcome, bool]:
    """续写一条确认。

    Returns:
        ``(outcome, claimed)``：``claimed`` 为 ``False`` 表示记录已过期
        （走过期回复链路，未认领新执行）。
    """
    pending = store.get_pending(confirm_id, user_id)
    if pending is None:
        raise ConfirmationNotFoundError
    if pending["status"] == "expired":
        outcome = await turn_runner.resume_pending(pending, allow=approved)
        return outcome, False
    if pending["status"] not in store.CLAIMABLE_STATUSES:
        raise ConfirmationAlreadyResolvedError
    claimed = store.claim_pending(confirm_id, user_id, to_status="done")
    if claimed is None:
        # 并发竞争：另一请求已认领，本请求不再次执行。
        raise ConfirmationAlreadyResolvedError
    outcome = await turn_runner.resume_pending(claimed, allow=approved)
    return outcome, True


async def cancel(confirm_id: str, user_id: int) -> dict[str, Any]:
    """用户主动取消确认：标记 ``cancelled``，不执行任何副作用。"""
    pending = store.get_pending(confirm_id, user_id)
    if pending is None:
        raise ConfirmationNotFoundError
    if pending["status"] not in store.CLAIMABLE_STATUSES:
        raise ConfirmationAlreadyResolvedError
    store.update_pending(confirm_id, user_id, status="cancelled")
    return {"id": confirm_id, "status": "cancelled"}
