"""能力层路由：GET /modules 模块清单；POST 动作回执上报；POST 服务端执行。

契约见 docs/app/2026-12-14-并行契约冻结.md §3。路由前缀由
``api/app_v1/router.py`` 统一挂在 ``/api/app/v1``，此处不再写前缀。
鉴权口径照抄 routes_world.py（``deps.current_user``）。

服务端可执行模块由 manifest 的 ``server_action`` 声明（note / reminder / call）：
- note：把 arg 落成一条 user_facts 记忆；
- reminder：服务端不弹通知，把「好，{时间}我提醒你」写进对话；
- call：记录一次拨出，真实跳转由客户端完成，不往聊天里写系统播报。
执行成功后向该角色线程追加一条自然的 assistant 消息，返回其 message_id；
重复 action_id 走幂等，不重复写消息。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from agent_modules import registry as module_registry
from agent_modules.audit import VALID_STATUSES, record_action
from api.app_v1 import deps
from api.app_v1.contracts import ERR_INPUT, ERR_MODULE, AppError
from api.database import User
from utils.local_time import parse_storage_ts, utc_to_local_naive

logger = logging.getLogger("api.app_v1.routes_modules")

router = APIRouter(tags=["app-v1"])

_IDEM_SCOPE = "module_run"


class ActionResultBody(BaseModel):
    """客户端动作回执：status 闭集 ok/failed/cancelled/denied。"""

    status: str
    detail: str = Field("", max_length=2000)
    module_id: str = Field("", max_length=64)
    character_id: str = Field("", max_length=128)


class ModuleRunBody(BaseModel):
    """服务端执行请求：arg 为动作参数（笔记内容 / 提醒时间|内容 / 通话对象）。"""

    module_id: str = Field(..., min_length=1, max_length=64)
    character_id: str = Field("", max_length=128)
    arg: str = Field("", max_length=2000)
    label: str = Field("", max_length=128)


class _RunFailureError(Exception):
    """模块执行失败：带一句人话，由路由转成 status=failed 回执。"""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


# ── 内部工具 ──────────────────────────────────────────────


def _structured_memory(orch: Any) -> Any:
    """从编排器取结构化记忆句柄（与 routes_chat 同口径）。"""
    memory = getattr(orch, "_memory", None) or orch.components.get("memory")
    if memory is None:
        return None
    return getattr(memory, "structured_memory", None) or getattr(memory, "_sm", None)


def _session_id(uid: int) -> str:
    """线程归属会话：owner 前缀必须等于当前用户，否则 GET thread 读不到。"""
    return f"{uid}:app"


def _standardize_time(raw: str) -> str:
    """把时间参数归一到北京时间 ``YYYY-MM-DD HH:MM``；解析不了就原样返回。"""
    raw = str(raw or "").strip()
    if not raw:
        return "稍后"
    parsed = parse_storage_ts(raw)
    if parsed is None:
        return raw
    return utc_to_local_naive(parsed).strftime("%Y-%m-%d %H:%M")


def _split_reminder(arg: str) -> tuple[str, str]:
    """提醒参数格式 ``{时间}|{内容}``；缺分隔符时整段视为内容。"""
    text = str(arg or "").strip()
    if "|" in text:
        time_part, content = text.split("|", 1)
        return time_part.strip(), content.strip()
    return "", text


def _dispatch(
    action: str,
    sm: Any,
    *,
    uid: int,
    cid: str,
    arg: str,
    label: str,
) -> str:
    """按 server_action 执行真副作用，返回写进对话的人话结果。"""
    if action == "note":
        fact = str(arg or "").strip()
        if not fact:
            raise _RunFailureError("这条笔记是空的，没记下来")
        sm.add_fact(
            fact,
            category="general",
            confidence=0.6,
            source="module:note",
            user_key=f"{uid}:app",
        )
        return "嗯，我记住了。"

    if action == "reminder":
        time_part, content = _split_reminder(arg)
        if not content:
            raise _RunFailureError("提醒内容是空的，没安排上")
        std_time = _standardize_time(time_part)
        return f"好，{std_time}我提醒你。"

    if action == "call":
        return "电话已经拨给她了"

    raise _RunFailureError("这个能力暂时跑不了")


def _run_payload(action_id: str, cached: dict[str, Any]) -> dict[str, Any]:
    """组装执行回执（幂等命中与新执行同构）。"""
    return {
        "action_id": action_id,
        "status": str(cached.get("status") or "ok"),
        "result": str(cached.get("result") or ""),
        "written_message_id": cached.get("written_message_id"),
    }


# ── 端点 ──────────────────────────────────────────────


@router.get("/modules")
async def list_modules(user: User = Depends(deps.current_user)) -> dict[str, Any]:
    """返回已内置模块清单 + 预留能力声明。

    ``items`` 为已实现模块；``capabilities`` 只占位（如 phone_control），
    不出现在 items 里。
    """
    registry = module_registry.get_registry()
    return {
        "items": registry.public_items(user_id=int(user.id)),
        "capabilities": registry.capabilities(),
    }


@router.post("/modules/actions/{action_id}/result")
async def report_action_result(
    action_id: str,
    body: ActionResultBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """上报某个动作标签的执行结果，写审计表；重复上报按覆盖处理。"""
    if body.status not in VALID_STATUSES:
        raise AppError(ERR_INPUT, "回执状态不对", status_code=400)

    record_action(
        action_id=action_id,
        user_id=int(user.id),
        character_id=body.character_id,
        module_id=body.module_id,
        status=body.status,
        detail=body.detail,
    )
    return {"ok": True}


@router.post("/modules/actions/{action_id}/run")
async def run_module_action(
    action_id: str,
    body: ModuleRunBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """服务端执行一个模块动作，成功后把结果写回该角色线程。

    - 未知 ``module_id`` → 404 + 错误信封；
    - 重复 ``action_id`` → 幂等返回既有结果，不重复写消息；
    - 执行失败 → ``status=failed`` + 人话 result，并写审计。
    """
    uid = int(user.id)
    action_id = action_id.strip()
    if not action_id:
        raise AppError(ERR_INPUT, "动作标识不能为空", status_code=400)

    # 幂等：命中既有记录直接回放，不再产生新副作用。
    cached = deps.idem_lookup(uid, _IDEM_SCOPE, action_id)
    if cached is not None:
        return _run_payload(action_id, cached)

    registry = module_registry.get_registry()
    module = registry.by_id(body.module_id, user_id=uid)
    if module is None:
        record_action(
            action_id=action_id,
            user_id=uid,
            character_id=body.character_id,
            module_id=body.module_id,
            status="failed",
            detail="未知能力",
        )
        raise AppError(ERR_MODULE, "这个能力还没装上", status_code=404)

    server_action = (module.server_action or "").strip()
    cid = (body.character_id or "").strip() or "default"
    # 角色不存在 / 不可见 → 404（与 chat 写路径同口径）。
    deps.character_card(cid)

    # 用户级模块开关：被关闭的模块直接拒绝，不执行服务端动作。
    from orchestrator import tool_gate

    plugin_id = tool_gate.module_plugin_id(body.module_id)
    from api.app_v1 import store as _store

    if not _store.is_plugin_enabled(uid, plugin_id):
        record_action(
            action_id=action_id,
            user_id=uid,
            character_id=cid,
            module_id=body.module_id,
            status="failed",
            detail="这个能力已被关闭",
        )
        raise AppError(ERR_MODULE, "这个能力已被关闭", status_code=403)

    if not server_action:
        result = "这个能力现在只能在手机上操作"
        record_action(
            action_id=action_id,
            user_id=uid,
            character_id=cid,
            module_id=body.module_id,
            status="failed",
            detail=result,
        )
        deps.idem_store(
            uid,
            _IDEM_SCOPE,
            action_id,
            {"status": "failed", "result": result, "written_message_id": None},
        )
        return {
            "action_id": action_id,
            "status": "failed",
            "result": result,
            "written_message_id": None,
        }

    orch = deps.orchestrator()
    sm = _structured_memory(orch)
    if sm is None:
        result = "她这边暂时记不住事"
        record_action(
            action_id=action_id,
            user_id=uid,
            character_id=cid,
            module_id=body.module_id,
            status="failed",
            detail=result,
        )
        deps.idem_store(
            uid,
            _IDEM_SCOPE,
            action_id,
            {"status": "failed", "result": result, "written_message_id": None},
        )
        return {
            "action_id": action_id,
            "status": "failed",
            "result": result,
            "written_message_id": None,
        }

    try:
        result = _dispatch(
            server_action,
            sm,
            uid=uid,
            cid=cid,
            arg=body.arg,
            label=body.label,
        )
        # 写回对话：仅追加 assistant 消息，不伪造用户消息。
        # 通话由客户端界面承接，不往聊天里塞一句"系统播报"。
        if server_action == "call":
            written_message_id = None
        else:
            msg_id = sm.add_chat(
                "assistant",
                result,
                session_id=_session_id(uid),
                character_id=cid,
                user_key=f"{uid}:app",
                channel="app",
            )
            written_message_id = str(msg_id)
    except _RunFailureError as exc:
        record_action(
            action_id=action_id,
            user_id=uid,
            character_id=cid,
            module_id=body.module_id,
            status="failed",
            detail=exc.detail,
        )
        deps.idem_store(
            uid,
            _IDEM_SCOPE,
            action_id,
            {"status": "failed", "result": exc.detail, "written_message_id": None},
        )
        return {
            "action_id": action_id,
            "status": "failed",
            "result": exc.detail,
            "written_message_id": None,
        }
    except Exception:  # noqa: BLE001 —— 执行异常统一转 failed 回执，不把堆栈漏给前端
        logger.exception("模块执行异常 action=%s module=%s", action_id, body.module_id)
        result = "这条刚才没办成，再试一次。"
        record_action(
            action_id=action_id,
            user_id=uid,
            character_id=cid,
            module_id=body.module_id,
            status="failed",
            detail=result,
        )
        deps.idem_store(
            uid,
            _IDEM_SCOPE,
            action_id,
            {"status": "failed", "result": result, "written_message_id": None},
        )
        return {
            "action_id": action_id,
            "status": "failed",
            "result": result,
            "written_message_id": None,
        }

    record_action(
        action_id=action_id,
        user_id=uid,
        character_id=cid,
        module_id=body.module_id,
        status="ok",
        detail=result,
    )
    deps.idem_store(
        uid,
        _IDEM_SCOPE,
        action_id,
        {
            "status": "ok",
            "result": result,
            "written_message_id": written_message_id,
        },
    )
    return {
        "action_id": action_id,
        "status": "ok",
        "result": result,
        "written_message_id": written_message_id,
    }
