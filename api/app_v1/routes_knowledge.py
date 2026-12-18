"""知识库 BFF（1.7.0）：角色知识的来源列表 / 粘贴入库 / URL 抓取 / 删除 / 搜索。

全部复用 `shisi.knowledge` 的真实 `CharacterKnowledgeService` 与 `SourceStore`，
不 mock、不返回假数据；入库即进入同一角色索引，对话侧检索读的也是这套索引
（见 `shisi.core.services.prompt_builder._get_knowledge_context`、
`orchestrator._init_mixin` 的知识注入点）。

角色访问统一走 `deps.character_card(character_id)` 校验同聊天权限。
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.app_v1 import deps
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


class KnowledgeDocumentBody(BaseModel):
    character_id: str = Field(default="default", max_length=128)
    title: str = Field("", min_length=0, max_length=200)
    content: str = Field("", min_length=0, max_length=20000)


class KnowledgeCrawlBody(BaseModel):
    character_id: str = Field(default="default", max_length=128)
    url: str = Field(..., min_length=1, max_length=1024)


class KnowledgeSearchBody(BaseModel):
    character_id: str = Field(default="default", max_length=128)
    query: str = Field(..., min_length=1, max_length=500)
    top_k: int = Field(5, ge=1, le=20)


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


# ── 端点 ──────────────────────────────────────────────


@router.get("/knowledge")
async def list_knowledge(
    character_id: str = Query("default"),
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """列当前角色知识库的真实来源 / 文档。"""
    deps.character_card(character_id)
    service = get_knowledge_service()
    data = service._source_store.read(character_id)  # noqa: SLF001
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


@router.post("/knowledge/crawl")
async def crawl_url(
    body: KnowledgeCrawlBody,
    user: User = Depends(deps.require_consent),
) -> dict[str, Any]:
    """抓取一个公网网页正文并入同一角色索引（source_id 形如 `url:<hash>`）。"""
    deps.character_card(body.character_id)
    url = _validate_public_url(body.url)
    title, text = await _fetch_page(url)
    texts = _chunk_text(text)
    if not texts:
        raise AppError(ERR_INPUT, "页面没提取到正文", status_code=400)

    source_key = f"url:{uuid.uuid4().hex[:12]}"
    service = get_knowledge_service()
    chunks = _chunks_for(source_key, "web", texts)
    service.upsert_source(
        body.character_id, source_key, "web", uuid.uuid4().hex, chunks
    )
    _annotate_source(body.character_id, source_key, title=title, url=url, kind="web")
    return {
        "ok": True,
        "source": {
            "source_id": source_key,
            "source": source_key,
            "kind": "web",
            "title": title,
            "url": url,
            "count": len(texts),
            "preview": texts[0][:_PREVIEW_LEN],
        },
        "total_chunks": len(texts),
    }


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
    data = service._source_store.read(character_id)  # noqa: SLF001
    remaining = sum(len(src.get("chunks", []) or []) for src in (data.get("sources", {}) or {}).values())
    return {"deleted": removed > 0, "total_chunks": remaining}


@router.post("/knowledge/search")
async def search_knowledge(
    body: KnowledgeSearchBody,
    user: User = Depends(deps.current_user),
) -> dict[str, Any]:
    """真实检索当前角色索引；返回命中块（text / source / source_id / score）。"""
    deps.character_card(body.character_id)
    service = get_knowledge_service()
    result = service.search(body.character_id, body.query, top_k=body.top_k)
    hits = [
        {
            "text": chunk.content,
            "source": chunk.source,
            "source_id": chunk.source_id,
            "score": round(float(chunk.score or 0.0), 4),
        }
        for chunk in result.get_top(body.top_k)
    ]
    return {"hits": hits}
