from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from shisi.knowledge.retriever import KeywordRetriever
from utils import json_state
from utils.project_paths import project_path

logger = logging.getLogger("shisi.knowledge.hot_topics")
_STATE_PATH: Path = project_path("data", "hot_topics.json")
_CONFIG_PATH: Path = project_path("config", "hot_topics.yaml")
DEFAULT_QUERIES: tuple[str, ...] = (
    "今日热搜 热点事件",
    "本周新闻热点 社会",
    "近期电影 电视剧 热议",
    "体育赛事 最新赛果",
    "科技 互联网 热门话题",
)
_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "queries": list(DEFAULT_QUERIES),
    "interval_minutes": 60,
    "ttl_hours": 48.0,
    "max_pool": 50,
    "max_results_per_query": 3,
    "max_items_inject": 2,
}
def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if f != f or f in (float("inf"), float("-inf")):
        return default
    n = int(f)
    return max(lo, min(hi, n))
def _clamp_float(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if f != f or f in (float("inf"), float("-inf")):
        return default
    return max(lo, min(hi, f))
def load_config(path: str | Path | None = None) -> dict[str, Any]:
    cfg = dict(_DEFAULTS)
    p = Path(path) if path is not None else _CONFIG_PATH
    raw: Any = None
    try:
        with open(p, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
    except FileNotFoundError:
        return cfg
    except Exception as e:  # noqa: BLE001 - 坏 yaml 视同缺省
        logger.warning("hot_topics.yaml 解析失败，全用默认值: %s", e)
        return cfg
    if not isinstance(raw, dict):
        return cfg
    cfg["enabled"] = bool(raw.get("enabled", cfg["enabled"]))
    queries = raw.get("queries")
    if isinstance(queries, list):
        cleaned = [str(q).strip() for q in queries if str(q).strip()]
        if cleaned:
            cfg["queries"] = cleaned
    cfg["interval_minutes"] = _clamp_int(raw.get("interval_minutes"), 5, 1440, cfg["interval_minutes"])
    cfg["ttl_hours"] = _clamp_float(raw.get("ttl_hours"), 1.0, 168.0, cfg["ttl_hours"])
    cfg["max_pool"] = _clamp_int(raw.get("max_pool"), 5, 200, cfg["max_pool"])
    cfg["max_results_per_query"] = _clamp_int(raw.get("max_results_per_query"), 1, 10, cfg["max_results_per_query"])
    cfg["max_items_inject"] = _clamp_int(raw.get("max_items_inject"), 1, 5, cfg["max_items_inject"])
    return cfg
def _norm_key(title: str, href: str) -> str:
    t = re.sub(r"\s+", "", title or "").lower()
    return t or str(href or "").strip().lower()
def read_pool(now: float | None = None) -> list[dict[str, Any]]:
    ts = time.time() if now is None else now
    data = json_state.read_json(_STATE_PATH, default={})
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    alive = [i for i in items if isinstance(i, dict) and float(i.get("expires_at", 0)) > ts]
    alive.sort(key=lambda i: (float(i.get("fetched_at", 0)), str(i.get("title", ""))), reverse=True)
    return alive
def _default_search(query: str, max_results: int) -> tuple[list[dict[str, str]], str]:
    try:
        from tools.builtin.search_tool import SearchTool
        result = SearchTool().execute(query=query, max_results=max_results)
    except Exception as e:  # noqa: BLE001 - 网络/依赖异常族全吞为降级
        logger.warning("热点搜索异常（降级）: %s: %s", type(e).__name__, str(e)[:120])
        return [], type(e).__name__
    if not getattr(result, "success", False):
        return [], str(getattr(result, "error", "") or "搜索失败")
    data = result.data if isinstance(result.data, list) else []
    return data, ""
def collect_once(
    search_fn: Callable[[str, int], tuple[list[dict[str, str]], str]] | None = None,
    now: float | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ts = time.time() if now is None else now
    cfg = config or load_config()
    search = search_fn or _default_search
    ttl_s = float(cfg["ttl_hours"]) * 3600.0
    candidates: list[dict[str, Any]] = []
    failed: list[str] = []
    for query in cfg["queries"]:
        try:
            results, err = search(str(query), int(cfg["max_results_per_query"]))
        except Exception as e:  # noqa: BLE001 - 单查询炸不影响其余
            logger.warning("热点查询失败 %r: %s", query, e)
            results, err = [], str(e)
        if err:
            failed.append(f"{query}({err})")
        for r in results or []:
            if not isinstance(r, dict):
                continue
            title = str(r.get("title", "")).strip()
            body = str(r.get("body", "")).strip()
            href = str(r.get("href", "")).strip()
            if not (title or body):
                continue
            candidates.append({
                "title": title[:120],
                "body": body[:300],
                "href": href[:300],
                "fetched_at": ts,
                "expires_at": ts + ttl_s,
            })
    stats = {"ok": not failed or bool(candidates), "added": 0, "duplicates": 0,
             "failed_queries": failed, "pool_size": 0}
    def _mutate(data: dict[str, Any]) -> dict[str, Any]:
        items = data.get("items")
        if not isinstance(items, list):
            items = []
        alive = [i for i in items if isinstance(i, dict) and float(i.get("expires_at", 0)) > ts]
        keys = {_norm_key(str(i.get("title", "")), str(i.get("href", ""))) for i in alive}
        for c in candidates:
            k = _norm_key(c["title"], c["href"])
            if not k or k in keys:
                stats["duplicates"] += 1
                continue
            keys.add(k)
            alive.append(c)
            stats["added"] += 1
        alive.sort(key=lambda i: (float(i.get("fetched_at", 0)), str(i.get("title", ""))), reverse=True)
        alive = alive[: int(cfg["max_pool"])]
        data["items"] = alive
        data["last_collect_at"] = ts
        stats["pool_size"] = len(alive)
        return data
    try:
        json_state.update_json(_STATE_PATH, _mutate, default={"items": [], "last_collect_at": 0})
    except Exception as e:  # noqa: BLE001 - 落盘炸只记日志
        logger.warning("热点池落盘失败（降级）: %s", e)
        stats["ok"] = False
        stats["error"] = str(e)[:200]
    return stats
def collect_if_due(now: float | None = None) -> dict[str, Any]:
    try:
        cfg = load_config()
        if not cfg["enabled"]:
            return {"skipped": "disabled"}
        ts = time.time() if now is None else now
        data = json_state.read_json(_STATE_PATH, default={})
        last = data.get("last_collect_at") if isinstance(data, dict) else None
        try:
            last_ts = float(last)
        except (TypeError, ValueError):
            last_ts = 0.0
        if ts - last_ts < float(cfg["interval_minutes"]) * 60.0:
            return {"skipped": "interval"}
        return collect_once(now=ts, config=cfg)
    except Exception as e:  # noqa: BLE001 - 供出/调度链上的兜底闸
        logger.warning("热点采集入口异常（降级）: %s", e)
        return {"ok": False, "error": str(e)[:200]}
def _persona_tokens(character_id: str) -> set[str]:
    if not character_id:
        return set()
    try:
        from api.deps import deps as _deps
        cm = getattr(getattr(_deps, "shisi_reg", None), "character_manager", None)
        card = cm.load_character(character_id) if cm else None
        data = getattr(card, "data", None)
        text = " ".join(
            str(getattr(data, f, "") or "")
            for f in ("name", "description", "personality")
        ) if data else ""
        return set(KeywordRetriever._tokenize(text))
    except Exception as e:  # noqa: BLE001 - 无卡可查退化为纯新近排序
        logger.debug("热点人设相关度取卡失败（退化新近序）: %s", e)
        return set()
def get_hot_context(
    character_id: str,
    now: float | None = None,
    max_items: int | None = None,
) -> str:
    try:
        cfg = load_config()
        if not cfg["enabled"]:
            return ""
        limit = int(max_items) if max_items else int(cfg["max_items_inject"])
        items = read_pool(now=now)
        if not items:
            return ""
        persona = _persona_tokens(character_id)
        if persona:
            def _score(i: dict[str, Any]) -> int:
                toks = set(KeywordRetriever._tokenize(
                    f"{i.get('title', '')} {i.get('body', '')}"))
                return len(toks & persona)
            items = sorted(items, key=lambda i: (_score(i), float(i.get("fetched_at", 0))), reverse=True)
        lines = [
            f"- {i.get('title', '')}：{i.get('body', '')}"
            for i in items[:limit]
        ]
        return "热点（近日公开资讯）：\n" + "\n".join(lines)
    except Exception as e:  # noqa: BLE001
        logger.warning("热点上下文读取失败（降级空）: %s", e)
        return ""
