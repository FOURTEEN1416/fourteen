"""Rust BM25 sidecar（agf-scorer）适配层。

仅当显式启用时通过 HTTP 调用 Rust 打分服务；任何失败（超时 / 非 2xx / 网络异常）
都返回 ``None`` 并由调用方回退 Python 循环打分，适配层不向上抛异常。

启用方式（二选一）：
- ``AGF_RUST_SCORER_URL`` 指向 sidecar（如 ``http://127.0.0.1:8766``）；
- 或 ``AGF_RUST_SCORER_ENABLED=1``，此时使用 :data:`DEFAULT_SCORER_URL`。

注意：生产 ``127.0.0.1:8765`` 是主服务 WebSocket 推送通道（见
``api/websocket_server.py`` 与 nginx 反代），打分 sidecar 不能占用，默认端口取 8766。
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import httpx

logger = logging.getLogger("rust-scorer")

DEFAULT_SCORER_URL = "http://127.0.0.1:8766"
REQUEST_TIMEOUT = 0.35

_lock = threading.Lock()
_client: httpx.Client | None = None

_stats: dict[str, int] = {"rust_calls": 0, "rust_fallbacks": 0, "rust_errors": 0}


def _base_url() -> str | None:
    url = os.environ.get("AGF_RUST_SCORER_URL")
    if url:
        return url
    if os.environ.get("AGF_RUST_SCORER_ENABLED") == "1":
        return DEFAULT_SCORER_URL
    return None


def _score_url() -> str | None:
    """打分端点：配置可以是 sidecar 根地址（同 ``DEFAULT_SCORER_URL``），也兼容已带 /bm25/score。"""
    base = _base_url()
    if not base:
        return None
    cleaned = base.rstrip("/")
    return cleaned if cleaned.endswith("/bm25/score") else f"{cleaned}/bm25/score"


def is_configured() -> bool:
    """是否已配置 Rust sidecar（env 开关存在即视为配置）。"""
    return _base_url() is not None


def _client_get() -> httpx.Client:
    global _client
    with _lock:
        if _client is None:
            _client = httpx.Client(timeout=REQUEST_TIMEOUT)
        return _client


def get_stats() -> dict[str, int]:
    """返回模块级统计快照（拷贝）。"""
    return dict(_stats)


def reset_stats() -> None:
    """清零统计（测试 / 基准用）。"""
    _stats["rust_calls"] = 0
    _stats["rust_fallbacks"] = 0
    _stats["rust_errors"] = 0


def score_bm25(
    k1: float,
    b: float,
    avg_doc_len: float,
    idf: Mapping[str, float],
    query: Iterable[tuple[str, float]],
    docs: Sequence[Mapping[str, Any]],
) -> list[tuple[int, float]] | None:
    """调用 Rust sidecar 计算 BM25 分数。

    :param k1: BM25 k1
    :param b: BM25 b
    :param avg_doc_len: 平均文档词长（0 时 Rust 侧返回 0）
    :param idf: 词 → idf 缓存（缺词 Rust 侧取 1.0）
    :param query: ``(词, q_count)`` 列表
    :param docs: ``{"id": int, "len": 词项总数, "tf": {词: 频次}}`` 序列
    :return: ``[(id, score), ...]``；未启用或任何失败时返回 ``None``
    """
    url = _score_url()
    if url is None:
        return None

    query_items = list(query)
    payload: dict[str, Any] = {
        "k1": k1,
        "b": b,
        "avg_doc_len": avg_doc_len,
        "idf": dict(idf),
        "query": [[word, count] for word, count in query_items],
        "docs": [{"id": int(doc["id"]), "len": int(doc["len"]), "tf": dict(doc["tf"])} for doc in docs],
    }

    _stats["rust_calls"] += 1
    headers: dict[str, str] = {}
    token = os.environ.get("AGF_SCORER_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        client = _client_get()
        resp = client.post(url, json=payload, headers=headers)
        if resp.status_code // 100 != 2:
            _stats["rust_errors"] += 1
            _stats["rust_fallbacks"] += 1
            logger.debug("[rust-scorer] non-2xx status=%s url=%s", resp.status_code, url)
            return None
        body = resp.json()
        scores = [(int(item["id"]), float(item["score"])) for item in body.get("scores", [])]
        return scores
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        _stats["rust_errors"] += 1
        _stats["rust_fallbacks"] += 1
        logger.debug("[rust-scorer] call failed: %s", exc)
        return None
