"""单聊：thread 历史 / messages 幂等发送 / stream SSE。

契约见 docs/app/contracts/02-app-v1-rest.md（§1 第 8–10 项、§2.5 AppMessage、
§3 幂等、§4 分页）与 03-realtime.md §1（单聊 SSE 事件序列）。

本文件只做 BFF 投影与转发，不含任何「导演 / 选人」逻辑；
路由前缀由 api/app_v1/router.py 统一加 /api/app/v1，此处不再写前缀。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from datetime import timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from api.app_v1 import deps, style, threads
from api.app_v1.contracts import (
    ERR_INPUT,
    ERR_INTERNAL,
    ERR_TIMEOUT,
    AppError,
    MessageBody,
    RecallBody,
)
from api.database import User
from utils.local_time import parse_storage_ts
from utils.session_key import owner_of

logger = logging.getLogger("api.app_v1.routes_chat")

router = APIRouter(tags=["app-v1"])


# ── 内部工具 ──────────────────────────────────────────────


def _new_id(prefix: str) -> str:
    """生成 App 侧消息标识（上游 process_message 不回传持久化 ID）。"""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _thread_id(cid: str) -> str:
    return f"chat:{cid}"


def _structured_memory(orch: Any) -> Any:
    """从编排器取结构化记忆句柄（与上游 chat_routes 同口径）。"""
    memory = getattr(orch, "_memory", None) or orch.components.get("memory")
    if memory is None:
        return None
    return getattr(memory, "structured_memory", None) or getattr(memory, "_sm", None)


def _ts_epoch(value: Any) -> int:
    """把存储时间戳解析成 UTC 纪元秒；无法解析时回退 0。"""
    parsed = parse_storage_ts(value)
    if parsed is None:
        return 0
    return int(parsed.replace(tzinfo=timezone.utc).timestamp())


def _emotion_payload(emotion: Any) -> dict[str, Any] | None:
    """上游情感态 → App emotion 事件负载；缺标签时不发 emotion 事件。"""
    if not isinstance(emotion, dict):
        return None
    label = str(emotion.get("primary_emotion") or emotion.get("label") or "")
    if not label:
        return None
    try:
        intensity = round(float(emotion.get("intensity") or 0.5), 2)
    except (TypeError, ValueError):
        intensity = 0.5
    return {"label": label, "intensity": intensity}


def _to_app_message(
    row: dict[str, Any],
    user: User,
    cid: str,
    card: dict[str, Any],
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """上游 chat_history 行 → AppMessage（DTO §2.5）。

    撤回的消息**不物理删除**：正文置空、保留 `recalled_at`，由前端渲染墓碑
    （「你撤回了一条消息」/「对方撤回了一条消息」）。
    """
    role = str(row.get("role") or "")
    if role == "user":
        kind, sender_id, name = "user", str(user.id), "我"
    elif role == "assistant":
        kind, sender_id, name = "character", cid, str(card.get("name") or cid)
    else:
        kind, sender_id, name = "system", cid, "系统"
    avatar = str(card.get("avatar_url") or card.get("avatar") or "")
    info = meta or {}
    recalled_at = int(info.get("recalled_at") or 0)
    text = str(row.get("content") or "")
    reply_to = str(info.get("reply_to") or "") or None
    reply_text = str(info.get("reply_text") or "")
    reply_sender = str(info.get("reply_sender") or "")
    reply_snippet = None
    # 历史里可能残留旧版写下的空引用快照（text/sender 皆空），不把它当引用块下发。
    if reply_to and (reply_text or reply_sender):
        reply_snippet = {
            "message_id": reply_to,
            "text": reply_text,
            "sender": reply_sender,
        }
    return {
        "message_id": str(row.get("id") or ""),
        "thread_id": _thread_id(cid),
        "client_msg_id": str(info.get("client_msg_id") or "") or None,
        "sender": {"kind": kind, "id": sender_id, "name": name, "avatar_url": avatar},
        "text": "" if recalled_at else text,
        "ts": _ts_epoch(row.get("created_at")),
        "emotion_tag": str(row.get("emotion_tag") or ""),
        "reply_to": reply_to,
        "reply_snippet": reply_snippet,
        "recalled_at": recalled_at,
        "recalled_by": str(info.get("recalled_by") or "") if recalled_at else "",
        "status": "sent",
        "mentions": [],
        "visibility": "private",
    }


def _query_thread_sync(
    sm: Any,
    user_id: int,
    cid: str,
    before_id: int,
    limit: int,
) -> list[dict[str, Any]]:
    """在同源 chat_history 表内按角色 + 归属拉历史；不另建消息表。

    归属口径：session_id 的 owner 必须等于当前用户；无 owner 的历史遗留行
    不参与跨用户读取（与上游 /api/chat/history 的隔离口径一致）。
    归属过滤**下推到 SQL**（`session_id LIKE '{uid}:%'`）：多个用户共用同一
    内置角色时，先在 Python 里截 `limit*2` 再筛会把本人的旧消息挤出窗口。
    """
    sql = (
        "SELECT id, role, content, emotion_tag, created_at, session_id, character_id, turn_id "
        "FROM chat_history WHERE character_id = ? AND session_id LIKE ?"
    )
    params: list[Any] = [cid, f"{int(user_id)}:%"]
    if before_id > 0:
        sql += " AND id < ?"
        params.append(before_id)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)

    with sm.get_connection() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()

    owned = [
        dict(row)
        for row in rows
        if owner_of(str(row["session_id"] or "")) == user_id
    ]
    owned.reverse()
    return owned[:limit]


def _sse(payload: dict[str, Any]) -> str:
    """组装一条 SSE 帧：data: <json>\\n\\n。"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


# ── 引用回复 ──────────────────────────────────────────


def _resolve_quote(user_id: int, cid: str, reply_to: str, card_name: str) -> dict[str, str]:
    """把 `reply_to` 解析成引用快照 {text, sender}。

    接受三种 id：
    * 历史行 id（纯数字）—— 从同源 chat_history 读，校验角色与归属；
    * 用户消息的 `client_msg_id` —— 经 app_message_meta 映射回历史行再取正文；
    * 她刚回复的 `m_xxx` —— 生成完成后也绑到真实历史行（见 `_bind_reply_id`）。

    meta 里存的 `reply_text/reply_sender` 是「那条消息自己引用了谁」，不是它的正文，
    所以这里一律回查被引消息的历史行；引用不到 / 已撤回 / 跨线程 → 4xx，不静默丢弃。
    """
    target = str(reply_to or "").strip()
    if not target:
        return {}
    meta = threads.by_client_id(user_id, target)
    row: dict[str, Any] | None = None
    if meta is not None:
        meta_thread = str(meta.get("thread_id") or "")
        if meta_thread and meta_thread != _thread_id(cid):
            raise deps.app_error(ERR_INPUT, "引用的消息不在这段对话里", retryable=False)
        if int(meta.get("recalled_at") or 0):
            raise deps.app_error(ERR_INPUT, "这条消息已经撤回了", retryable=False)
        row_id = str(meta.get("message_id") or "")
        if row_id.isdigit():
            row = _fetch_row_sync(user_id, cid, int(row_id))
    elif target.isdigit():
        row_meta = threads.meta_of(user_id, [target]).get(target)
        if row_meta is not None and int(row_meta.get("recalled_at") or 0):
            raise deps.app_error(ERR_INPUT, "这条消息已经撤回了", retryable=False)
        row = _fetch_row_sync(user_id, cid, int(target))
    if row is not None:
        role = str(row.get("role") or "")
        if role in ("user", "assistant"):
            return {
                "text": str(row.get("content") or "")[:200],
                "sender": "我" if role == "user" else card_name,
            }
    raise deps.app_error(ERR_INPUT, "引用的消息不在这段对话里", retryable=False)


def _fetch_row_sync(user_id: int, cid: str, row_id: int) -> dict[str, Any] | None:
    """按行 id 取一条历史（校验角色 + 归属）。"""
    try:
        orch = deps.orchestrator()
        sm = _structured_memory(orch)
        if sm is None:
            return None
        with sm.get_connection() as conn:
            row = conn.execute(
                "SELECT id, role, content, session_id FROM chat_history "
                "WHERE id=? AND character_id=?",
                (row_id, cid),
            ).fetchone()
    except Exception:  # noqa: BLE001
        return None
    if row is None:
        return None
    if owner_of(str(row["session_id"] or "")) != user_id:
        return None
    return dict(row)


def _latest_row_id(user_id: int, cid: str, session_id: str, role: str) -> str:
    """本轮刚写入的历史行 id（按角色取）：把 App 侧消息 id 绑到真实历史行。"""
    if not session_id or role not in ("user", "assistant"):
        return ""
    try:
        orch = deps.orchestrator()
        sm = _structured_memory(orch)
        if sm is None:
            return ""
        with sm.get_connection() as conn:
            row = conn.execute(
                "SELECT id, session_id FROM chat_history "
                "WHERE character_id=? AND role=? AND session_id=? "
                "ORDER BY id DESC LIMIT 1",
                (cid, role, session_id),
            ).fetchone()
    except Exception:  # noqa: BLE001
        return ""
    if row is None:
        return ""
    if owner_of(str(row["session_id"] or "")) != user_id:
        return ""
    return str(row["id"])


def _latest_user_row_id(user_id: int, cid: str, session_id: str) -> str:
    """本轮刚写入的用户行 id：用于把 client_msg_id 绑到真实历史行（撤回/引用用）。"""
    return _latest_row_id(user_id, cid, session_id, "user")


def _bind_reply_id(user_id: int, cid: str, session_id: str, reply_id: str) -> None:
    """把她这次的回复 id（m_xxx）绑到真实历史行：引用她的回复与撤回校验都靠它。"""
    if not reply_id or not session_id:
        return
    try:
        row_id = _latest_row_id(user_id, cid, session_id, "assistant")
        if not row_id:
            return
        threads.put_meta(
            user_id,
            row_id,
            client_msg_id=reply_id,
            thread=_thread_id(cid),
        )
    except Exception:  # noqa: BLE001 —— 绑定失败不影响回复本身
        logger.debug("绑定回复 id 失败（忽略）", exc_info=True)


# ── 端点 ──────────────────────────────────────────────


@router.get("/chat/{cid}/thread")
async def get_thread(
    cid: str,
    before_id: int = Query(0, ge=0, description="上一页最小消息 ID，严格小于该 ID"),
    limit: int = Query(30, ge=1, le=100),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """单聊历史分页（上游 /api/chat/history 同源数据，DTO §2.5）。"""
    user_id = int(user.id)
    orch = deps.orchestrator()
    card = deps.character_card(cid)
    sm = _structured_memory(orch)
    session_id = deps.ensure_session(user_id, "", cid)
    if sm is None:
        return {
            "messages": [],
            "next_before_id": None,
            "session_id": session_id,
        }

    rows = await asyncio.to_thread(_query_thread_sync, sm, user_id, cid, before_id, limit)
    metas = threads.meta_of(user_id, [str(r.get("id") or "") for r in rows])
    messages = [
        _to_app_message(row, user, cid, card, metas.get(str(row.get("id") or "")))
        for row in rows
    ]
    next_before_id = int(rows[0]["id"]) if rows else None
    return {
        "messages": messages,
        "next_before_id": next_before_id,
        "session_id": session_id,
    }


@router.post("/chat/{cid}/messages")
async def send_message(
    cid: str,
    body: MessageBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """发单聊消息（幂等；契约 §3）。

    重放命中返回既有 message_id 且 duplicate=true；未命中调
    orch.process_message，落幂等记录后返回 duplicate=false。
    """
    user_id = int(user.id)
    orch = deps.orchestrator()
    # 无 LLM → 503 APP_OFFLINE，不静默降级（L6 同口径）。
    deps.llm_of(orch)
    # 角色不存在 / 不可见 → APP_CHARACTER_NOT_FOUND（不回 403）。
    card = deps.character_card(cid)

    scope = f"chat:{cid}"
    client_msg_id = (body.client_msg_id or "").strip()
    if client_msg_id:
        cached = deps.idem_lookup(user_id, scope, client_msg_id)
        if cached is not None:
            return {
                "message_id": str(cached["message_id"]),
                "session_id": str(cached["session_id"]),
                "duplicate": True,
            }

    quote = _resolve_quote(
        user_id, cid, body.reply_to, str(card.get("name") or cid)
    )
    # P0-1：同一个 (user, direct, cid) 永远拿到同一个 session，第二轮才记得第一轮。
    session_id = deps.ensure_session(user_id, body.session_id, cid)
    result = await orch.process_message(
        body.text,
        session_id=session_id,
        message_type=body.message_type,
        character_id=cid,
        user_id=user_id,
    )

    raw_reply = str(result.get("reply") or "")
    bubbles = style.plan_bubbles(raw_reply)
    reply_text = "\n".join(bubbles) if bubbles else raw_reply
    reply_id = _new_id("m")
    # 回复 id 绑到真实历史行：刚发出的回复立刻可被引用，撤回校验也能认出它不是用户消息。
    _bind_reply_id(user_id, cid, session_id, reply_id)
    payload: dict[str, Any] = {
        "message_id": reply_id,
        "session_id": session_id,
        "reply": reply_text,
        "bubbles": bubbles,
        "emotion": result.get("emotion"),
    }
    if client_msg_id:
        deps.idem_store(user_id, scope, client_msg_id, payload)
        _bind_client_id(user_id, cid, session_id, client_msg_id, body.reply_to, quote)

    return {
        "message_id": reply_id,
        "session_id": session_id,
        "duplicate": False,
        "bubbles": bubbles,
    }


def _bind_client_id(
    user_id: int,
    cid: str,
    session_id: str,
    client_msg_id: str,
    reply_to: str = "",
    quote: dict[str, str] | None = None,
) -> None:
    """把 client_msg_id 绑到刚落库的用户消息行（撤回与引用都依赖这条映射）。"""
    if not client_msg_id:
        return
    try:
        row_id = _latest_user_row_id(user_id, cid, session_id)
        if not row_id:
            return
        threads.put_meta(
            user_id,
            row_id,
            client_msg_id=client_msg_id,
            thread=f"chat:{cid}",
            reply_to=str(reply_to or ""),
            reply_text=str((quote or {}).get("text") or ""),
            reply_sender=str((quote or {}).get("sender") or ""),
        )
    except Exception:  # noqa: BLE001 —— 绑定失败不影响消息本身
        logger.debug("绑定 client_msg_id 失败（忽略）", exc_info=True)


@router.post("/chat/{cid}/messages/{message_id}/recall")
async def recall_message(
    cid: str,
    message_id: str,
    body: RecallBody | None = None,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """撤回自己的消息（P0-5/D09–D10）：打墓碑，不物理删除。

    归属校验：只能撤回自己发的；别人的消息返回 422，不泄露是否存在。
    """
    user_id = int(user.id)
    deps.character_card(cid)
    target = str(message_id or "").strip()
    if not target:
        raise deps.app_error(ERR_INPUT, "没找到这条消息", retryable=False)

    # 墓碑必须打在真实历史行上（历史回包按行 id 查 meta），所以先把
    # client_msg_id / 回复 id 还原成行 id；同时按角色校验，只能撤自己发的。
    mine = False
    canonical = target
    meta = threads.by_client_id(user_id, target)
    if meta is not None:
        meta_thread = str(meta.get("thread_id") or "")
        if meta_thread and meta_thread != _thread_id(cid):
            raise deps.app_error(ERR_INPUT, "只能撤回自己发的消息", retryable=False)
        row_id = str(meta.get("message_id") or "")
        if row_id.isdigit():
            row = _fetch_row_sync(user_id, cid, int(row_id))
            if row is not None and str(row.get("role") or "") == "user":
                mine = True
                canonical = row_id
    elif target.isdigit():
        row = _fetch_row_sync(user_id, cid, int(target))
        if row is not None and str(row.get("role") or "") == "user":
            mine = True
    if not mine:
        raise deps.app_error(ERR_INPUT, "只能撤回自己发的消息", retryable=False)

    threads.recall(user_id, canonical, by="user")
    return {
        "message_id": canonical,
        "recalled_at": int(time.time()),
        "recalled_by": "user",
    }


@router.post("/chat/{cid}/stream")
async def stream_message(
    cid: str,
    body: MessageBody,
    user: User = Depends(deps.require_consent),
) -> StreamingResponse:
    """单聊流式 SSE（03-realtime.md §1）。

    事件序列：ack → typing{state:true} → emotion(可选) → typing{state:false} →
    bubble×N → done → [DONE]；异常发 error 事件后再 [DONE]。

    **为什么不是 token 流**：1.2.0 把模型原文逐字吐给前端，于是「带句号的长段落」
    原封不动上了屏。风格必须是确定性的，所以这里服务端先攒全文、做去标点与拆条，
    再把 `bubble` 一条条推出去——用户看到的是「她一条条发过来」，不是打字机。

    断连（CancelledError）必须 aclose 上游生成器。
    """
    user_id = int(user.id)
    orch = deps.orchestrator()
    deps.llm_of(orch)
    card = deps.character_card(cid)

    scope = f"chat:{cid}"
    client_msg_id = (body.client_msg_id or "").strip()
    user_msg_id = client_msg_id or _new_id("u")
    reply_id = _new_id("m")
    quote = _resolve_quote(user_id, cid, body.reply_to, str(card.get("name") or cid))
    session_id = deps.ensure_session(user_id, body.session_id, cid)
    cfg = style.style_of(threads.get_style(user_id, cid))

    cached: dict[str, Any] | None = None
    if client_msg_id:
        cached = deps.idem_lookup(user_id, scope, client_msg_id)
    # 重放：复用既有回复消息 ID，不新生成
    if cached is not None:
        reply_id = str(cached.get("message_id") or reply_id)

    async def _event_gen() -> AsyncIterator[str]:
        stream_gen: AsyncIterator[dict[str, Any]] | None = None
        reply_parts: list[str] = []
        emotion: Any = None
        try:
            # 1) ack：携带服务端回传的用户消息 ID + 这段对话的 session_id
            yield _sse(
                {
                    "type": "ack",
                    "thread_id": _thread_id(cid),
                    "message_id": user_msg_id,
                    "client_msg_id": client_msg_id,
                    "session_id": session_id,
                    "ts": int(time.time()),
                }
            )
            # 2) 打字态开启
            yield _sse({"type": "typing", "state": True})

            if cached is not None:
                # 重放：直接回放既有结果，不再触发 LLM
                reply_parts = [str(cached.get("reply") or "")]
                emotion = cached.get("emotion")
            else:
                stream_gen = orch.process_message_stream(
                    body.text,
                    session_id=session_id,
                    message_type=body.message_type,
                    character_id=cid,
                    user_id=user_id,
                )
                async for event in stream_gen:
                    if not isinstance(event, dict):
                        continue
                    etype = event.get("type")
                    if etype == "token":
                        # 只做进度，不外发：外发就是 1.2.0 的错
                        piece = str(event.get("content") or "")
                        if piece:
                            reply_parts.append(piece)
                    elif etype == "done":
                        if event.get("reply"):
                            reply_parts = [str(event["reply"])]
                        emotion = event.get("emotion")
                        break
                    elif etype == "error":
                        raise AppError(
                            ERR_INTERNAL,
                            str(event.get("error") or "stream failed"),
                            retryable=False,
                        )

            raw_reply = "".join(reply_parts)
            # 3) 确定性风格后处理：去标点 + 拆条 + 撞句式修正
            clean = style.de_punctuate(raw_reply, keep_ellipsis=False)
            clean = style.diversify(
                clean, _recent_assistant_texts(user_id, cid, session_id)
            )
            bubbles = style.plan_bubbles(clean, style=cfg)
            if not bubbles and clean:
                bubbles = [clean]

            # 4) emotion（可选）：情感态存在且有标签时发一次
            emotion_payload = _emotion_payload(emotion)
            if emotion_payload is not None:
                yield _sse(
                    {"type": "emotion", "message_id": reply_id, "emotion": emotion_payload}
                )

            # 5) 打字态关闭（bubble 前必须发一次）
            yield _sse({"type": "typing", "state": False})

            # 6) 一条条发过来（每条带延迟，前端按 delay 逐条上屏）
            for idx, piece in enumerate(bubbles):
                yield _sse(
                    {
                        "type": "bubble",
                        "message_id": reply_id,
                        "index": idx,
                        "total": len(bubbles),
                        "text": piece,
                        "delay_ms": style.reply_delay_ms([piece], cfg),
                    }
                )

            # 7) done 之前落幂等与绑定：客户端一收到 done 就引用 / 撤回也查得到。
            reply_text = "\n".join(bubbles)
            if cached is None:
                if client_msg_id:
                    deps.idem_store(
                        user_id,
                        scope,
                        client_msg_id,
                        {
                            "message_id": reply_id,
                            "session_id": session_id,
                            "reply": reply_text,
                            "bubbles": bubbles,
                            "emotion": emotion,
                        },
                    )
                    _bind_client_id(
                        user_id, cid, session_id, client_msg_id, body.reply_to, quote
                    )
                _bind_reply_id(user_id, cid, session_id, reply_id)

            # 8) done：权威全文 = 气泡按行拼接（前端以此校准）
            yield _sse(
                {
                    "type": "done",
                    "message_id": reply_id,
                    "session_id": session_id,
                    "text": reply_text,
                    "bubbles": bubbles,
                    "ts": int(time.time()),
                }
            )
            yield "data: [DONE]\n\n"
        except asyncio.CancelledError:
            # 断连：关闭上游生成器后再向上抛
            with contextlib.suppress(Exception):
                if stream_gen is not None:
                    await stream_gen.aclose()
            raise
        except AppError as exc:
            yield _sse(
                {
                    "type": "error",
                    "error_code": exc.code,
                    "detail": exc.detail,
                    "retryable": exc.retryable,
                }
            )
            yield "data: [DONE]\n\n"
        except TimeoutError:
            yield _sse(
                {
                    "type": "error",
                    "error_code": ERR_TIMEOUT,
                    "detail": "她走神了一下",
                    "retryable": True,
                }
            )
            yield "data: [DONE]\n\n"
        except Exception:
            logger.exception("单聊流异常 cid=%s", cid)
            yield _sse(
                {
                    "type": "error",
                    "error_code": ERR_INTERNAL,
                    "detail": "刚才没接上，再试一次。",
                    "retryable": False,
                }
            )
            yield "data: [DONE]\n\n"
        finally:
            with contextlib.suppress(Exception):
                if stream_gen is not None:
                    await stream_gen.aclose()

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _recent_assistant_texts(
    user_id: int, cid: str, session_id: str = "", limit: int = 2
) -> list[str]:
    """取最近两条她的回复，用于撞句式检测（读不到就返回空，不影响主流程）。

    只读**当前会话**（`session_id`）或**本人**的回复；不能跨用户读同一角色的
    回复，否则别的用户聊过什么会影响本账号的改写。
    """
    try:
        orch = deps.orchestrator()
        sm = _structured_memory(orch)
        if sm is None:
            return []
        sql = (
            "SELECT content FROM chat_history "
            "WHERE character_id=? AND role='assistant'"
        )
        params: list[Any] = [cid]
        if session_id:
            sql += " AND session_id=?"
            params.append(session_id)
        else:
            sql += " AND session_id LIKE ?"
            params.append(f"{int(user_id)}:%")
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with sm.get_connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
    except Exception:  # noqa: BLE001
        return []
    return [str(r["content"] or "") for r in reversed(rows)]
