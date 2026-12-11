from __future__ import annotations

import concurrent.futures
import logging
import re
import time
import warnings
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote, urlparse

from tools.base_tool import BaseTool, ToolResult

logger = logging.getLogger("search_tool")
warnings.filterwarnings("ignore", message=r".*renamed to `ddgs`.*", category=RuntimeWarning)
try:
    from duckduckgo_search import DDGS
    HAS_DDG = True
except ImportError:
    HAS_DDG = False
_DDG_TIMEOUT = 6.0
_DDG_CIRCUIT_TTL = 300.0
_DDG_BLOCKED_UNTIL = 0.0
_DDG_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=1, thread_name_prefix="ddg"
)
_BING_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
_BREADCRUMB_TITLE_RE = re.compile(r"^\S*https?://")
def _clean_title(title: str, href: str) -> str:
    t = (title or "").strip()
    if not t:
        return ""
    if _BREADCRUMB_TITLE_RE.match(t) or ("›" in t and "http" in t):
        try:
            parsed = urlparse(href or "")
            host = (parsed.hostname or "").removeprefix("www.")
            tail = (parsed.path or "").rstrip("/").rsplit("/", 1)[-1]
            if host:
                return f"{host} — {tail}" if tail else host
        except ValueError:
            pass
        return href or t
    return t
class SearchTool(BaseTool):
    name = "search"
    description = "搜索网页信息（Bing RSS 为主，Bing 网页与 DuckDuckGo 降级）"
    permission_level = "public"
    parameters_schema = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "搜索关键词",
            },
            "max_results": {
                "type": "integer",
                "description": "最大结果数，默认5",
            },
        },
        "required": ["query"],
    }
    def health_check(self) -> dict[str, Any]:
        try:
            import requests  # noqa: F401
            from bs4 import BeautifulSoup  # noqa: F401
            bing_ok = True
        except ImportError:
            bing_ok = False
        available = bing_ok or HAS_DDG
        error = "" if available else "缺少 requests/beautifulsoup4，且无 DuckDuckGo 兜底"
        return {
            "available": available,
            "error": error,
            "primary": "bing_rss" if bing_ok else ("duckduckgo" if HAS_DDG else ""),
            "backends": {"bing_rss": bing_ok, "bing": bing_ok, "duckduckgo": HAS_DDG},
        }
    def execute(self, query: str = "", max_results: int = 5, **kwargs) -> ToolResult:
        if not query:
            return ToolResult(False, error="query is required")
        errors: list[str] = []
        rss = self._bing_rss_search(query, max_results)
        if rss.success:
            return rss
        errors.append(f"bing_rss({rss.error})")
        bing = self._bing_search(query, max_results)
        if bing.success:
            return bing
        errors.append(f"bing({bing.error})")
        if HAS_DDG:
            ddg = self._ddg_search(query, max_results)
            if ddg.success:
                return ddg
            errors.append(f"duckduckgo({ddg.error})")
        return ToolResult(False, error="搜索暂不可用：" + "；".join(errors))
    def _bing_rss_search(self, query: str, max_results: int = 5) -> ToolResult:
        try:
            import requests
            from bs4 import BeautifulSoup
        except ImportError as e:
            return ToolResult(False, error=f"缺少依赖: {e}")
        try:
            resp = requests.get(
                "https://www.bing.com/search",
                params={"q": query, "format": "rss"},
                timeout=10,
                headers={"User-Agent": _BING_UA},
                allow_redirects=True,
            )
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception as e:  # noqa: BLE001 - requests/XML 异常族
            return ToolResult(False, error=f"请求或解析失败: {type(e).__name__}")
        items: list[dict[str, str]] = []
        for node in root.findall(".//item"):
            if len(items) >= max_results:
                break
            title = (node.findtext("title") or "").strip()
            href = (node.findtext("link") or "").strip()
            raw_body = (node.findtext("description") or "").strip()
            body = BeautifulSoup(raw_body, "html.parser").get_text(" ", strip=True) if raw_body else ""
            title = _clean_title(title, href)
            if not (title or body):
                continue
            items.append({"title": title, "body": body, "href": href})
        if items:
            return ToolResult(True, data=items)
        return ToolResult(False, error="RSS 未解析到结果")
    def _bing_search(self, query: str, max_results: int = 5) -> ToolResult:
        try:
            import requests
            from bs4 import BeautifulSoup
        except ImportError as e:
            return ToolResult(False, error=f"缺少依赖: {e}")
        url = f"https://www.bing.com/search?q={quote(query)}"
        try:
            resp = requests.get(url, timeout=10, headers={"User-Agent": _BING_UA})
            resp.raise_for_status()
        except Exception as e:  # noqa: BLE001 - requests 异常族 + 网络异常
            return ToolResult(False, error=f"请求失败: {type(e).__name__}")
        soup = BeautifulSoup(resp.text, "html.parser")
        items: list[dict[str, str]] = []
        for li in soup.select("li.b_algo"):
            if len(items) >= max_results:
                break
            anchor = li.select_one("h2 a") or li.select_one("h2")
            href = ""
            if anchor is not None and anchor.name == "a":
                href = anchor.get("href", "") or ""
            title = _clean_title(anchor.get_text(strip=True) if anchor else "", href)
            p = li.select_one("p")
            body = p.get_text(strip=True) if p else ""
            if not (title or body):
                continue
            items.append({"title": title, "body": body, "href": href})
        if items:
            return ToolResult(True, data=items)
        return ToolResult(False, error="未解析到结果")
    @staticmethod
    def _ddg_raw(query: str, max_results: int) -> list[dict[str, Any]]:
        with DDGS() as ddgs:
            return list(ddgs.text(query, max_results=max_results))
    def _ddg_search(self, query: str, max_results: int = 5) -> ToolResult:
        global _DDG_BLOCKED_UNTIL
        if time.monotonic() < _DDG_BLOCKED_UNTIL:
            return ToolResult(False, error="ddg 熔断中（上次超时）")
        try:
            raw = _DDG_EXECUTOR.submit(self._ddg_raw, query, max_results).result(
                timeout=_DDG_TIMEOUT
            )
        except concurrent.futures.TimeoutError:
            _DDG_BLOCKED_UNTIL = time.monotonic() + _DDG_CIRCUIT_TTL
            logger.warning(
                "DuckDuckGo 超时（>%.0fs）→ 熔断 %.0fs", _DDG_TIMEOUT, _DDG_CIRCUIT_TTL
            )
            return ToolResult(False, error=f"ddg 超时(>{_DDG_TIMEOUT:.0f}s)")
        except Exception as e:  # noqa: BLE001 - DDG 抛自有异常类型
            logger.warning(
                "DuckDuckGo 不可用（降级）：%s: %s", type(e).__name__, str(e)[:120]
            )
            return ToolResult(False, error=type(e).__name__)
        items = [
            {
                "title": _clean_title(r.get("title", ""), r.get("href", "")),
                "body": r.get("body", ""),
                "href": r.get("href", ""),
            }
            for r in raw
        ]
        items = [i for i in items if i["title"] or i["body"]]
        if items:
            return ToolResult(True, data=items)
        return ToolResult(False, error="未返回结果")
