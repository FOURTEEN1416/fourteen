"""记忆：「她记得的」——事实 + 情景回忆的读 / 改 / 删（DTO §2.2，C06/C07/J05）。

数据源：

* 事实（`user_facts`，结构化记忆 sqlite）：按 `user_key` 前缀归属过滤；
* 情景（`episodic_memory`，向量库）：metadata 带 `episode_id / session_id /
  summary / importance / timestamp`，按 `session_id` 前缀归属过滤。

两类记忆严格按当前登录用户隔离；`kind=all` 合并返回，`kind=fact` 保持旧行为。
"""

from __future__ import annotations

import logging
import time
from datetime import timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from api.app_v1 import deps
from api.app_v1.contracts import ERR_INPUT
from api.database import User
from utils.local_time import parse_storage_ts
from utils.session_key import owner_of  # noqa: F401 —— 与读侧同口径的归属判定

logger = logging.getLogger("api.app_v1.routes_memories")

router = APIRouter(tags=["app-v1"])

# 上游 category 取值 → App 中文类目（§2.2：偏好/习惯/关系/经历/约定）。
_CATEGORY_MAP: dict[str, str] = {
    "preference": "偏好",
    "habit": "习惯",
    "relationship": "关系",
    "commitment": "约定",
}
_FALLBACK_CATEGORY = "经历"

_MAX_LIMIT = 50
_DEFAULT_LIMIT = 20

_EPISODE_PREFIX = "episode:"


class MemoryPatch(BaseModel):
    fact: str | None = None
    text: str | None = None
    category: str | None = None
    confidence: float | None = None


# ── 句柄 ──────────────────────────────────────────────


def _memory() -> Any:
    try:
        orch = deps.orchestrator()
    except Exception:  # noqa: BLE001 —— 编排器未就绪
        return None
    return getattr(orch, "_memory", None) or orch.components.get("memory")


def _sm() -> Any:
    mem = _memory()
    if mem is None:
        return None
    return getattr(mem, "structured_memory", None) or getattr(mem, "_sm", None)


def _vm() -> Any:
    mem = _memory()
    if mem is None:
        return None
    return getattr(mem, "vector_memory", None) or getattr(mem, "vm", None)


def _episode_coll(vm: Any) -> Any:
    return getattr(vm, "_collections", {}).get("episodic_memory") if vm else None


def _epoch(value: Any) -> int:
    """存储时间戳 → UTC 纪元秒；无法解析回退 0。"""
    parsed = parse_storage_ts(value)
    if parsed is None:
        return 0
    return int(parsed.replace(tzinfo=timezone.utc).timestamp())


def _normalize_category(raw: Any) -> str:
    text = str(raw or "").strip()
    if text in set(_CATEGORY_MAP.values()) | {_FALLBACK_CATEGORY}:
        return text
    return _CATEGORY_MAP.get(text.lower(), _FALLBACK_CATEGORY)


# ── 事实 ──────────────────────────────────────────────


def _load_facts(
    user_id: int,
    limit: int,
    offset: int = 0,
    q: str = "",
    category: str = "",
) -> tuple[list[dict[str, Any]], int]:
    """读取当前用户的事实记忆 + 总数；任何异常降级为空。"""
    sm = _sm()
    if sm is None:
        return [], 0
    prefix = f"{user_id}:"
    try:
        with sm.get_connection() as conn:
            rows = conn.execute(
                "SELECT id, fact, category, confidence, created_at, updated_at "
                "FROM user_facts "
                "WHERE status = 'active' AND (user_key = '' OR substr(user_key, 1, ?) = ?) "
                "ORDER BY COALESCE(updated_at, created_at) DESC, id DESC LIMIT ? OFFSET ?",
                (len(prefix), prefix, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS n FROM user_facts "
                "WHERE status = 'active' AND (user_key = '' OR substr(user_key, 1, ?) = ?)",
                (len(prefix), prefix),
            ).fetchone()
    except Exception:  # noqa: BLE001 —— 旧库缺表/句柄失效
        logger.warning("user_facts 读取失败，记忆降级: user=%s", user_id)
        return [], 0

    items: list[dict[str, Any]] = []
    want_category = _normalize_category(category) if category else ""
    needle = (q or "").strip().lower()
    for row in rows:
        fact = str(row["fact"] or "").strip()
        if not fact:
            continue
        if needle and needle not in fact.lower():
            continue
        if want_category:
            cat = _normalize_category(row["category"])
            if cat != want_category:
                continue
        try:
            confidence = float(row["confidence"] or 0.5)
        except (TypeError, ValueError):
            confidence = 0.5
        confidence = min(1.0, max(0.0, confidence))
        category_norm = _normalize_category(row["category"])
        row_keys = row.keys()
        items.append(
            {
                "id": str(row["id"]),
                "kind": "fact",
                "text": fact,
                "fact": fact,
                "category": category_norm,
                "created_at": _epoch(
                    row["updated_at"] if "updated_at" in row_keys else row["created_at"]
                )
                or _epoch(row["created_at"]),
                "confidence": confidence,
                "source": "对话提炼",
                "editable": True,
            }
        )
    return items, int((total or {"n": 0})["n"])


def count_facts(user_id: int) -> int:
    """状态中心用：记忆条数（读不到返回 0）。"""
    _items, total = _load_facts(user_id, 1, 0)
    return total


# ── 情景回忆 ────────────────────────────────────────────


def _load_episodes(
    user_id: int,
    limit: int,
    offset: int = 0,
    q: str = "",
    category: str = "",
) -> tuple[list[dict[str, Any]], int]:
    """读取当前用户的情景回忆（向量库 episodic_memory）；归属不符一律剔除。"""
    vm = _vm()
    coll = _episode_coll(vm)
    if coll is None:
        return [], 0
    prefix = f"{user_id}:"
    want_category = _normalize_category(category) if category else ""
    needle = (q or "").strip().lower()
    try:
        got = coll.get(where={"type": "episode"}, include=["metadatas", "documents"])
    except Exception:  # noqa: BLE001
        logger.warning("情景记忆读取失败，降级为空: user=%s", user_id)
        return [], 0

    ids = got.get("ids") or []
    metas = got.get("metadatas") or []
    docs = got.get("documents") or []
    rows: list[dict[str, Any]] = []
    for i, eid in enumerate(ids):
        meta = metas[i] if i < len(metas) else {}
        sid = str(meta.get("session_id") or "")
        # 严格归属：session_id 必须以当前用户前缀开头；裸会话/他人会话不计入。
        if not sid.startswith(prefix):
            continue
        content = str(docs[i] if i < len(docs) else "").strip()
        if not content:
            continue
        summary = str(meta.get("summary") or "").strip()
        text = summary or content
        if needle and needle not in text.lower() and needle not in content.lower():
            continue
        if want_category and want_category != _FALLBACK_CATEGORY:
            continue
        try:
            importance = float(meta.get("importance", 0.5))
        except (TypeError, ValueError):
            importance = 0.5
        importance = min(1.0, max(0.0, importance))
        try:
            created = int(meta.get("timestamp") or 0)
        except (TypeError, ValueError):
            created = 0
        episode_id = str(meta.get("episode_id") or eid)
        rows.append(
            {
                "id": f"{_EPISODE_PREFIX}{episode_id}",
                "kind": "episode",
                "text": text,
                "fact": text,
                "category": _FALLBACK_CATEGORY,
                "confidence": importance,
                "created_at": created,
                "source": "情景回忆",
                "editable": True,
                "_doc_id": eid,
                "_meta": dict(meta),
                "_content": content,
            }
        )
    rows.sort(key=lambda r: r["created_at"], reverse=True)
    total = len(rows)
    return rows[offset : offset + limit], total


def _find_episode(vm: Any, episode_id: str, user_id: int) -> dict[str, Any] | None:
    """按 episode_id 定位一条情景记忆，并校验归属当前用户。"""
    coll = _episode_coll(vm)
    if coll is None:
        return None
    prefix = f"{user_id}:"
    try:
        got = coll.get(where={"episode_id": episode_id}, include=["metadatas", "documents"])
    except Exception:  # noqa: BLE001
        return None
    ids = got.get("ids") or []
    metas = got.get("metadatas") or []
    docs = got.get("documents") or []
    for i, eid in enumerate(ids):
        meta = metas[i] if i < len(metas) else {}
        sid = str(meta.get("session_id") or "")
        if sid.startswith(prefix):
            return {
                "doc_id": eid,
                "meta": dict(meta),
                "content": str(docs[i] if i < len(docs) else ""),
            }
    return None


# ── 端点 ──────────────────────────────────────────────


@router.get("/memories")
async def memories(
    cid: str = Query("", description="角色 id（事实表无角色列，预留过滤位）"),
    kind: str = Query("fact", pattern="^(all|fact|episode)$"),
    q: str = Query("", description="按 text/fact 关键词过滤"),
    category: str = Query("", description="按类别筛：偏好/习惯/关系/经历/约定"),
    limit: int = Query(_DEFAULT_LIMIT, ge=1, le=_MAX_LIMIT),
    offset: int = Query(0, ge=0),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """用户被她记住的小事：偏好/习惯/关系/经历/约定 + 情景回忆（DTO §2.2）。"""
    uid = int(user.id)
    fact_items, fact_total = ([], 0)
    ep_items, ep_total = ([], 0)
    if kind in ("all", "fact"):
        fact_items, fact_total = _load_facts(uid, limit, offset, q, category)
    if kind in ("all", "episode"):
        ep_items, ep_total = _load_episodes(uid, limit, offset, q, category)

    if kind == "fact":
        items, total = fact_items, fact_total
    elif kind == "episode":
        items, total = ep_items, ep_total
    else:
        merged = fact_items + ep_items
        merged.sort(key=lambda r: r["created_at"], reverse=True)
        items = merged[offset : offset + limit]
        total = fact_total + ep_total

    for it in items:
        it.pop("_doc_id", None)
        it.pop("_meta", None)
        it.pop("_content", None)
    return {
        "items": items,
        "total": total,
        "counts": {"facts": fact_total, "episodes": ep_total},
    }


@router.patch("/memories/{memory_id}")
async def patch_memory(
    memory_id: str,
    body: MemoryPatch,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """用户更正一条记忆（事实 / 情景按 id 前缀路由，严格校验归属）。"""
    uid = int(user.id)
    if memory_id.startswith(_EPISODE_PREFIX):
        return _patch_episode(uid, memory_id, body)
    return _patch_fact(uid, memory_id, body)


def _patch_fact(
    uid: int, memory_id: str, body: MemoryPatch
) -> dict[str, Any]:
    sm = _sm()
    if sm is None:
        raise deps.app_error(ERR_INPUT, "记忆还没准备好", retryable=True)
    prefix = f"{uid}:"
    sets: list[str] = []
    params: list[Any] = []
    new_text = body.text if body.text is not None else body.fact
    if new_text is not None:
        text = str(new_text).strip()
        if not text:
            raise deps.app_error(ERR_INPUT, "这条记不住", retryable=False)
        sets.append("fact=?")
        params.append(text[:500])
    if body.category is not None:
        sets.append("category=?")
        params.append(_normalize_category(body.category))
    if body.confidence is not None:
        sets.append("confidence=?")
        params.append(max(0.0, min(1.0, float(body.confidence))))
    if not sets:
        return {"updated": False, "id": memory_id}
    sets.append("updated_at=?")
    params.append(int(time.time()))
    params.extend([int(memory_id), len(prefix), prefix])
    try:
        with sm.get_connection() as conn:
            cur = conn.execute(
                f"UPDATE user_facts SET {', '.join(sets)} WHERE id=? "
                "AND (user_key='' OR substr(user_key,1,?)=?)",
                tuple(params),
            )
    except Exception as exc:  # noqa: BLE001
        raise deps.app_error(ERR_INPUT, "这条没改成功", retryable=True) from exc
    return {"updated": cur.rowcount > 0, "id": memory_id}


def _patch_episode(
    uid: int, memory_id: str, body: MemoryPatch
) -> dict[str, Any]:
    vm = _vm()
    episode_id = memory_id[len(_EPISODE_PREFIX) :]
    found = _find_episode(vm, episode_id, uid)
    if found is None:
        raise deps.app_error(ERR_INPUT, "这条没找到", retryable=False)

    new_text = body.text if body.text is not None else body.fact
    content = found["content"]
    if new_text is not None:
        content = str(new_text).strip()
        if not content:
            raise deps.app_error(ERR_INPUT, "这条记不住", retryable=False)
    meta = dict(found["meta"])
    if body.confidence is not None:
        meta["importance"] = max(0.0, min(1.0, float(body.confidence)))
    meta["timestamp"] = time.time()

    coll = _episode_coll(vm)
    doc_id = vm.document_id("text", content, meta)
    try:
        coll.delete(ids=[found["doc_id"]])
        coll.upsert(documents=[content], metadatas=[meta], ids=[doc_id])
    except Exception as exc:  # noqa: BLE001
        raise deps.app_error(ERR_INPUT, "这条没改成功", retryable=True) from exc
    return {"updated": True, "id": memory_id}


@router.delete("/memories/{memory_id}")
async def delete_memory(
    memory_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """删一条记忆（事实软删 / 情景向量删除；严格隔离归属）。"""
    uid = int(user.id)
    if memory_id.startswith(_EPISODE_PREFIX):
        return _delete_episode(uid, memory_id)
    return _delete_fact(uid, memory_id)


def _delete_fact(uid: int, memory_id: str) -> dict[str, Any]:
    sm = _sm()
    if sm is None:
        raise deps.app_error(ERR_INPUT, "记忆还没准备好", retryable=True)
    prefix = f"{uid}:"
    try:
        with sm.get_connection() as conn:
            cur = conn.execute(
                "UPDATE user_facts SET status='deleted', updated_at=? WHERE id=? "
                "AND (user_key='' OR substr(user_key,1,?)=?)",
                (int(time.time()), int(memory_id), len(prefix), prefix),
            )
    except Exception as exc:  # noqa: BLE001
        raise deps.app_error(ERR_INPUT, "这条没删掉", retryable=True) from exc
    return {"deleted": cur.rowcount > 0, "id": memory_id}


def _delete_episode(uid: int, memory_id: str) -> dict[str, Any]:
    vm = _vm()
    episode_id = memory_id[len(_EPISODE_PREFIX) :]
    found = _find_episode(vm, episode_id, uid)
    if found is None:
        raise deps.app_error(ERR_INPUT, "这条没找到", retryable=False)
    coll = _episode_coll(vm)
    try:
        coll.delete(ids=[found["doc_id"]])
    except Exception as exc:  # noqa: BLE001
        raise deps.app_error(ERR_INPUT, "这条没删掉", retryable=True) from exc
    return {"deleted": True, "id": memory_id}


@router.delete("/memories")
async def clear_memories(
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """清空当前用户全部活跃事实 + 情景记忆；只影响当前 user。"""
    uid = int(user.id)
    deleted = 0

    sm = _sm()
    if sm is not None:
        prefix = f"{uid}:"
        try:
            with sm.get_connection() as conn:
                cur = conn.execute(
                    "UPDATE user_facts SET status='deleted', updated_at=? "
                    "WHERE status='active' AND (user_key='' OR substr(user_key,1,?)=?)",
                    (int(time.time()), len(prefix), prefix),
                )
                deleted += int(cur.rowcount or 0)
        except Exception:  # noqa: BLE001
            logger.warning("清空事实记忆失败: user=%s", uid)

    vm = _vm()
    coll = _episode_coll(vm)
    if coll is not None:
        prefix = f"{uid}:"
        try:
            got = coll.get(where={"type": "episode"}, include=["metadatas"])
            ids = got.get("ids") or []
            metas = got.get("metadatas") or []
            mine = [
                eid
                for i, eid in enumerate(ids)
                if str((metas[i] if i < len(metas) else {}).get("session_id") or "").startswith(prefix)
            ]
            if mine:
                coll.delete(ids=mine)
                deleted += len(mine)
        except Exception:  # noqa: BLE001
            logger.warning("清空情景记忆失败: user=%s", uid)

    return {"deleted": deleted}
