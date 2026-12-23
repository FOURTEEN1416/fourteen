"""知识库 BFF（1.7.0）：角色知识的来源列表 / 粘贴入库 / URL 抓取 / 删除 / 搜索。

全部复用 `shisi.knowledge` 的真实 `CharacterKnowledgeService` 与 `SourceStore`，
不 mock、不返回假数据；入库即进入同一角色索引，对话侧检索读的也是这套索引
（见 `shisi.core.services.prompt_builder._get_knowledge_context`、
`orchestrator._init_mixin` 的知识注入点）。

角色访问统一走 `deps.character_card(character_id)` 校验同聊天权限。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.app_v1 import deps
from api.app_v1 import store_v18_knowledge as tasks
from api.app_v1.contracts import ERR_INPUT, ERR_INTERNAL, AppError
from api.database import User
from shisi.knowledge.character_knowledge_service import get_knowledge_service
from shisi.knowledge.retriever import KnowledgeChunk

logger = logging.getLogger("api.app_v1.routes_knowledge")

router = APIRouter(tags=["app-v1"])

_CHUNK_MAX = 1000
_FETCH_TIMEOUT = 8.0
_PREVIEW_LEN = 120
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# 来源快照短 TTL 缓存：列表页每次读 SourceStore 都是一次文件打开 + JSON 解析；
# 写路径（入库 / 编辑 / 删除）仅失效本进程缓存，其他 worker 最长在 5s TTL 后收敛。
_SOURCE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_SOURCE_TTL_SEC = 5.0


def _read_source_snapshot(character_id: str) -> dict[str, Any]:
    service = get_knowledge_service()
    cached = _SOURCE_CACHE.get(character_id)
    now = time.monotonic()
    if cached is not None and now - cached[0] < _SOURCE_TTL_SEC:
        return cached[1]
    data = service._source_store.read(character_id)  # noqa: SLF001
    _SOURCE_CACHE[character_id] = (now, data)
    return data


def _evict_source(character_id: str) -> None:
    _SOURCE_CACHE.pop(character_id, None)


class KnowledgeDocumentBody(BaseModel):
    character_id: str = Field(default="default", max_length=128)
    title: str = Field("", min_length=0, max_length=200)
    content: str = Field("", min_length=0, max_length=20000)


class KnowledgeCrawlBody(BaseModel):
    character_id: str = Field(default="default", max_length=128)
    url: str = Field(..., min_length=1, max_length=1024)
    # true → 立即返回 task_id，轮询 GET /knowledge/tasks/{task_id}；
    # false（默认，1.7.0 同步契约）→ 等抓取落库后回传 legacy `source` 字段。
    async_task: bool = Field(default=False, alias="async")
    model_config = {"populate_by_name": True}


class KnowledgeSearchBody(BaseModel):
    character_id: str = Field(default="default", max_length=128)
    query: str = Field(..., min_length=1, max_length=500)
    top_k: int = Field(5, ge=1, le=20)


class SourceEditBody(BaseModel):
    character_id: str = Field(default="default", max_length=128)
    title: str | None = Field(None, max_length=200)
    content: str | None = Field(None, max_length=20000)


# ── 工具 ──────────────────────────────────────────────


def _chunk_text(text: str) -> list[str]:
    """按段落 / 句子把长文切成 ≤1000 字的块（与现有知识索引同一入库口径）。"""
    text = re.sub(r"\n{3,}", "\n\n", (text or "").strip())
    if not text:
        return []
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    buf = ""
    for para in paragraphs:
        if len(para) <= _CHUNK_MAX:
            if len(buf) + len(para) + 2 <= _CHUNK_MAX:
                buf = f"{buf}\n\n{para}" if buf else para
            else:
                if buf:
                    chunks.append(buf)
                buf = para
            continue
        if buf:
            chunks.append(buf)
            buf = ""
        sentences = re.split(r"(?<=[。！？!?；;])", para)
        sbuf = ""
        for sent in sentences:
            if len(sbuf) + len(sent) <= _CHUNK_MAX:
                sbuf += sent
            else:
                if sbuf:
                    chunks.append(sbuf)
                sbuf = sent[:_CHUNK_MAX]
        if sbuf:
            buf = sbuf
    if buf:
        chunks.append(buf)
    return chunks


def _validate_public_url(raw: str) -> str:
    """只放行公网 http/https；拒绝 localhost / 私网 / 链路本地 / 内网域名。"""
    url = str(raw or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise AppError(ERR_INPUT, "只支持 http/https 链接", status_code=400)
    host = (parsed.hostname or "").lower().strip()
    if not host:
        raise AppError(ERR_INPUT, "链接格式不对", status_code=400)
    if host in {"localhost", "::1", "0.0.0.0", "ip6-localhost"}:
        raise AppError(ERR_INPUT, "该地址不能抓取", status_code=400)
    if host.endswith((".local", ".internal", ".lan", ".localhost")):
        raise AppError(ERR_INPUT, "该地址不能抓取", status_code=400)
    parts = host.split(".")
    if len(parts) == 4 and parts[0].isdigit():
        first, second = int(parts[0]), int(parts[1])
        if first == 10 or first == 127:
            raise AppError(ERR_INPUT, "该地址不能抓取", status_code=400)
        if first == 172 and 16 <= second <= 31:
            raise AppError(ERR_INPUT, "该地址不能抓取", status_code=400)
        if first == 192 and second == 168:
            raise AppError(ERR_INPUT, "该地址不能抓取", status_code=400)
        if first == 169 and second == 254:
            raise AppError(ERR_INPUT, "该地址不能抓取", status_code=400)
    return url


async def _fetch_page(url: str) -> tuple[str, str]:
    """真实 HTTP 抓取网页标题与正文；网络 / 状态错误返回 502 信封。"""
    try:
        async with httpx.AsyncClient(
            timeout=_FETCH_TIMEOUT, follow_redirects=True, headers={"User-Agent": _UA}
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            html = resp.text
    except httpx.HTTPError as exc:
        raise AppError(
            ERR_INTERNAL, "网页抓取失败", status_code=502, retryable=True
        ) from exc
    soup = BeautifulSoup(html, "html.parser")
    title = ""
    if soup.title and soup.title.string:
        title = soup.title.string.strip()
    for tag in soup(["script", "style", "noscript", "nav", "footer"]):
        tag.decompose()
    parts = [p.get_text(" ", strip=True) for p in soup.find_all(["p", "h1", "h2", "h3", "li"])]
    text = "\n".join(p for p in parts if p)
    return title or url, text


def _chunks_for(source_key: str, kind: str, texts: list[str]) -> list[KnowledgeChunk]:
    return [
        KnowledgeChunk(content=text, source=kind, source_id=f"{source_key}:#{idx}")
        for idx, text in enumerate(texts)
    ]


def _annotate_source(
    character_id: str, source_key: str, *, title: str, url: str, kind: str
) -> None:
    """把标题 / URL 等来源元数据写入 SourceStore（不改 chunks，无需重建索引）。"""
    store = get_knowledge_service()._source_store  # noqa: SLF001
    with store.transaction(character_id, create=True) as data:
        sources = data.setdefault("sources", {})
        src = sources.get(source_key)
        if isinstance(src, dict):
            src["title"] = title
            src["url"] = url
            src["kind"] = kind


def _source_summary(source_key: str, src: dict[str, Any]) -> dict[str, Any]:
    chunks = src.get("chunks", []) or []
    preview = ""
    if chunks:
        preview = str(chunks[0].get("content") or "")[:_PREVIEW_LEN]
    return {
        "source_id": source_key,
        "source": source_key,
        "kind": str(src.get("kind") or ""),
        "title": str(src.get("title") or source_key),
        "url": str(src.get("url") or ""),
        "count": len(chunks),
        "preview": preview,
    }


def _snippet(content: str, query: str) -> str:
    """围绕首个命中词截 120 字片段；命中不到则取块首段。"""
    text = str(content or "").strip()
    if not text:
        return ""
    needle = (query or "").strip().lower()
    pos = -1
    if needle:
        pos = text.lower().find(needle)
    if pos < 0:
        for token in re.findall(r"[\w一-龥]+", needle):
            if len(token) >= 2:
                pos = text.lower().find(token)
                if pos >= 0:
                    break
    if pos < 0:
        return text[:_PREVIEW_LEN]
    start = max(0, pos - 40)
    end = min(len(text), start + _PREVIEW_LEN)
    return text[start:end]


# ── 端点 ──────────────────────────────────────────────


@router.get("/knowledge")
async def list_knowledge(
    character_id: str = Query("default"),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """列当前角色知识库的真实来源 / 文档。"""
    deps.character_card(character_id)
    data = _read_source_snapshot(character_id)
    sources = data.get("sources", {}) or {}
    items = [_source_summary(key, src) for key, src in sources.items()]
    total_chunks = sum(item["count"] for item in items)
    return {
        "character_id": character_id,
        "total_chunks": total_chunks,
        "sources": items,
    }


@router.post("/knowledge/documents")
async def add_document(
    body: KnowledgeDocumentBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """粘贴一段文字入库；按 1000 字切块，source_id 形如 `doc:<uuid>`。"""
    deps.character_card(body.character_id)
    title = body.title.strip()
    content = body.content.strip()
    if not title or not content:
        raise AppError(ERR_INPUT, "标题和内容都不能为空", status_code=400)

    texts = _chunk_text(content)
    if not texts:
        raise AppError(ERR_INPUT, "内容为空", status_code=400)
    source_key = f"doc:{uuid.uuid4().hex[:12]}"
    service = get_knowledge_service()
    chunks = _chunks_for(source_key, "document", texts)
    service.upsert_source(
        body.character_id, source_key, "document", uuid.uuid4().hex, chunks
    )
    _annotate_source(
        body.character_id, source_key, title=title, url="", kind="document"
    )
    _evict_source(body.character_id)
    return {
        "ok": True,
        "source": {
            "source_id": source_key,
            "source": source_key,
            "kind": "document",
            "title": title,
            "url": "",
            "count": len(texts),
            "preview": texts[0][:_PREVIEW_LEN],
        },
        "total_chunks": len(texts),
    }


@router.get("/knowledge/characters")
async def list_knowledge_characters(
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """当前用户可见角色列表；每个角色带是否已入库与块数，供 App 切换 character_id。

    索引隔离边界：`SourceStore` 按 `{character_id}.json` 分文件落盘，BM25 索引
    同样按角色分文件（`{character_id}.json`）；不同角色的块互不混入。
    同一角色的知识对拥有该角色的用户共享（与 1.7.0 口径一致，不按 user 再分目录）。
    """
    service = get_knowledge_service()
    out: list[dict[str, Any]] = []
    for cid in deps.visible_character_ids(user):
        card = deps.character_card(cid)
        data = service._source_store.read(cid)  # noqa: SLF001
        sources = data.get("sources", {}) or {}
        chunk_count = sum(len(src.get("chunks", []) or []) for src in sources.values())
        out.append(
            {
                "id": cid,
                "name": str(card.get("name") or cid),
                "indexed": chunk_count > 0,
                "chunk_count": chunk_count,
            }
        )
    return {"characters": out}


@router.post("/knowledge/crawl")
async def crawl_url(
    body: KnowledgeCrawlBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """抓取公网网页正文并入同一角色索引（source_id 形如 `url:<hash>`）。

    任务落 `app_v18_knowledge_task`，四阶段 fetch→parse→chunk→index 推进度。
    `async=true` 立即回 task_id 供轮询；默认 false 保持 1.7.0 同步契约：
    等终态后在响应里同时回传 legacy `source` / `total_chunks` 字段。
    """
    deps.character_card(body.character_id)
    url = _validate_public_url(body.url)
    uid = int(user.id)
    task_id = tasks.create_task(uid, body.character_id, url)
    asyncio.create_task(_run_crawl_task(task_id, uid, body.character_id, url))

    if body.async_task:
        return {"task_id": task_id, "status": "running"}

    info = await tasks.wait_terminal(task_id, uid, timeout=30.0)
    if info is None or info["status"] != "done":
        detail = (info or {}).get("error") or "网页抓取失败"
        raise AppError(ERR_INTERNAL, detail, status_code=502, retryable=True)
    service = get_knowledge_service()
    src = (
        service._source_store.read(body.character_id)  # noqa: SLF001
        .get("sources", {})
        .get(info["source_id"])
    )
    source = _source_summary(info["source_id"], src or {})
    return {
        "ok": True,
        "task_id": task_id,
        "source": source,
        "total_chunks": source["count"],
    }


async def _run_crawl_task(
    task_id: str, user_id: int, character_id: str, url: str
) -> None:
    """后台执行：fetch → parse → chunk → index；阶段间检查取消标记。"""
    service = get_knowledge_service()
    try:
        if tasks.is_canceled(task_id, user_id):
            return tasks.finish_task(task_id, user_id, "canceled")

        tasks.set_stage(task_id, user_id, "fetch", 20)
        title, text = await _fetch_page(url)
        if tasks.is_canceled(task_id, user_id):
            return tasks.finish_task(task_id, user_id, "canceled")

        tasks.set_stage(task_id, user_id, "parse", 40)
        text = re.sub(r"\n{3,}", "\n\n", (text or "").strip())
        if tasks.is_canceled(task_id, user_id):
            return tasks.finish_task(task_id, user_id, "canceled")

        tasks.set_stage(task_id, user_id, "chunk", 60)
        texts = _chunk_text(text)
        if not texts:
            raise AppError(ERR_INPUT, "页面没提取到正文", status_code=400)
        if tasks.is_canceled(task_id, user_id):
            return tasks.finish_task(task_id, user_id, "canceled")

        tasks.set_stage(task_id, user_id, "index", 90)
        source_key = f"url:{uuid.uuid4().hex[:12]}"
        chunks = _chunks_for(source_key, "web", texts)
        service.upsert_source(
            character_id, source_key, "web", uuid.uuid4().hex, chunks
        )
        _annotate_source(character_id, source_key, title=title, url=url, kind="web")
        _evict_source(character_id)
        tasks.finish_task(task_id, user_id, "done", source_id=source_key)
    except AppError as exc:
        tasks.finish_task(task_id, user_id, "failed", error=exc.detail)
    except Exception:  # noqa: BLE001 —— 任务内异常落库，不向外抛
        logger.exception("知识抓取任务失败: task=%s", task_id)
        tasks.finish_task(task_id, user_id, "failed", error="网页抓取失败")


@router.get("/knowledge/tasks/{task_id}")
async def get_crawl_task(
    task_id: str,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """查询抓取任务状态：status / progress / stage / error / source_id。"""
    info = tasks.get_task(task_id, int(user.id))
    if info is None:
        raise AppError(ERR_INPUT, "任务不存在", status_code=404)
    return {
        "task_id": info["task_id"],
        "status": info["status"],
        "progress": int(info["progress"]),
        "stage": info["stage"],
        "source_id": info["source_id"],
        "error": info["error"],
    }


@router.post("/knowledge/tasks/{task_id}/cancel")
async def cancel_crawl_task(
    task_id: str,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """置取消标记；worker 在阶段间中止，终态为 canceled。"""
    ok = tasks.request_cancel(task_id, int(user.id))
    if not ok:
        raise AppError(ERR_INPUT, "任务不存在或已结束", status_code=404)
    return {"task_id": task_id, "canceled": True}


@router.put("/knowledge/sources/{source_id}")
async def edit_source(
    source_id: str,
    body: SourceEditBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """编辑来源标题 / 正文；正文变更后按新文本切块并重建该源索引。"""
    deps.character_card(body.character_id)
    service = get_knowledge_service()
    store = service._source_store  # noqa: SLF001
    data = store.read(body.character_id)
    src = (data.get("sources", {}) or {}).get(source_id)
    if src is None:
        raise AppError(ERR_INPUT, "这条来源不存在", status_code=404)

    kind = str(src.get("kind") or "document")
    title = (
        body.title.strip()
        if body.title is not None
        else str(src.get("title") or source_id)
    )
    url = str(src.get("url") or "")

    if body.content is not None:
        texts = _chunk_text(body.content)
        if not texts:
            raise AppError(ERR_INPUT, "内容为空", status_code=400)
        chunks = _chunks_for(source_id, kind, texts)
        service.upsert_source(
            body.character_id, source_id, kind, uuid.uuid4().hex, chunks
        )
        _annotate_source(body.character_id, source_id, title=title, url=url, kind=kind)
    else:
        _annotate_source(body.character_id, source_id, title=title, url=url, kind=kind)
    _evict_source(body.character_id)

    latest = store.read(body.character_id).get("sources", {}).get(source_id) or {}
    source = _source_summary(source_id, latest)
    total = sum(
        len(s.get("chunks", []) or [])
        for s in (store.read(body.character_id).get("sources", {}) or {}).values()
    )
    return {"ok": True, "source": source, "total_chunks": total}


@router.delete("/knowledge/sources/{source_id}")
async def remove_source(
    source_id: str,
    character_id: str = Query("default"),
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """删除指定来源；返回删除后剩余块数。"""
    deps.character_card(character_id)
    service = get_knowledge_service()
    removed = service.remove_source(character_id, source_id)
    _evict_source(character_id)
    data = service._source_store.read(character_id)  # noqa: SLF001
    remaining = sum(len(src.get("chunks", []) or []) for src in (data.get("sources", {}) or {}).values())
    return {"deleted": removed > 0, "total_chunks": remaining}


@router.get("/knowledge/sources/{source_id}/chunks")
async def list_source_chunks(
    source_id: str,
    character_id: str = Query("default"),
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """分页读某来源的原始块；每块带 chunk_index 与字符 offset 便于 App 定位。"""
    deps.character_card(character_id)
    service = get_knowledge_service()
    data = service._source_store.read(character_id)  # noqa: SLF001
    src = (data.get("sources", {}) or {}).get(source_id)
    if src is None:
        raise AppError(ERR_INPUT, "这条来源不存在", status_code=404)
    raw = src.get("chunks", []) or []
    total = len(raw)
    page: list[dict[str, Any]] = []
    offset_acc = 0
    for i, item in enumerate(raw):
        content = str(item.get("content") or "")
        if offset <= i < offset + limit:
            page.append(
                {
                    "chunk_index": i,
                    "offset": offset_acc,
                    "content": content,
                    "source_id": str(item.get("source_id") or f"{source_id}:#{i}"),
                }
            )
        offset_acc += len(content)
    return {"source_id": source_id, "total": total, "chunks": page}


@router.post("/knowledge/search")
async def search_knowledge(
    body: KnowledgeSearchBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """真实检索当前角色索引；命中项带 source_id / chunk_index / offset / snippet。"""
    deps.character_card(body.character_id)
    service = get_knowledge_service()
    result = service.search(body.character_id, body.query, top_k=body.top_k)
    sources = (
        service._source_store.read(body.character_id).get("sources", {}) or {}  # noqa: SLF001
    )
    hits: list[dict[str, Any]] = []
    for chunk in result.get_top(body.top_k):
        source_key, _, idx = chunk.source_id.rpartition(":#")
        src = sources.get(source_key) or {}
        src_chunks = src.get("chunks", []) or []
        chunk_index = int(idx) if idx.isdigit() and src_chunks else 0
        offset = sum(len(str(c.get("content") or "")) for c in src_chunks[:chunk_index])
        hits.append(
            {
                "text": chunk.content,
                "source": chunk.source,
                "source_id": chunk.source_id,
                "score": round(float(chunk.score or 0.0), 4),
                "chunk_index": chunk_index,
                "offset": offset,
                "snippet": _snippet(chunk.content, body.query),
            }
        )
    return {"hits": hits}
