from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger("persona_extractor.web_enricher")
_AGENT_REACH_PATH = os.environ.get("AGENT_REACH_PATH")
@dataclass
class RawDocument:
    url: str = ""
    title: str = ""
    content: str = ""
    source: str = ""
    score: float = 0.0
@dataclass
class EnrichResult:
    character_id: str = ""
    character_name: str = ""
    documents_found: int = 0
    documents_processed: int = 0
    chunks_generated: int = 0
    chunks_added: int = 0
    sources_used: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0
_SEARCH_QUERIES = [
    "{name} 角色介绍",
    "{name} 性格分析",
    "{name} 人物设定",
    "{name} 经典台词",
    "{name} 背景故事",
    "{name} 性格特点",
]
_PERSONA_EXTRACTION_PROMPT = """从以下文本中提取关于"{name}"的角色人设信息。
只提取明确与这个人设相关的信息，忽略无关内容。

文本内容：
```
{content}
```

请提取以下维度的信息（每个维度一行，用 | 分隔）：
维度1 - 核心性格：用3-5个关键词描述核心性格（如：温柔、傲娇、病娇）
维度2 - 背景设定：角色的身份、经历、世界观设定
维度3 - 行为模式：角色习惯性的行为方式
维度4 - 说话风格：语气词、口癖、常用表达
维度5 - 经典台词：角色最具代表性的台词

格式要求：
核心性格 | 关键词1、关键词2、关键词3
背景设定 | 一句话描述
行为模式 | 一句话描述
说话风格 | 一句话描述
经典台词 | 如果文本中有经典台词，摘录1-2句

如果某个维度没有相关信息，写"无相关信息"。
"""
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
_JINA_READER_BASE = "https://r.jina.ai"
class DirectScraper:
    NAME = "direct_scrape"
    @staticmethod
    def scrape(url: str, timeout: int = 15) -> RawDocument:
        doc = RawDocument(url=url, source=DirectScraper.NAME)
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        try:
            r = requests.get(url, headers=_HEADERS, timeout=timeout)
            r.encoding = "utf-8"
            if r.status_code != 200:
                logger.debug("HTTP %d: %s", r.status_code, url)
                return doc
            soup = BeautifulSoup(r.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header",
                             "aside", "noscript", "iframe", "form", "button"]):
                tag.decompose()
            title_tag = soup.find("title")
            doc.title = title_tag.get_text(strip=True) if title_tag else ""
            main_content = soup.find("article") or soup.find("main") or soup.find(
                class_=re.compile(r"(article|content|main|post|entry|text)")
            )
            target = main_content if main_content else soup
            text = target.get_text(separator="\n", strip=True)
            lines = [line.strip() for line in text.split("\n")
                     if line.strip() and len(line.strip()) > 15]
            doc.content = "\n\n".join(lines[:200])
        except requests.RequestException as e:
            logger.debug("抓取失败 %s: %s", url, e)
        except Exception as e:
            logger.debug("解析失败 %s: %s", url, e)
        return doc
class AgentReachSource:
    NAME = "agent_reach"
    def __init__(self):
        self._bili_available = self._check_bili()
        self._mcporter_available = self._check_mcporter()
    @staticmethod
    def _check_bili() -> bool:
        try:
            r = subprocess.run(
                ["bili", "--version"],
                capture_output=True, text=True, timeout=5,
            )
            return r.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return False
    @staticmethod
    def _check_mcporter() -> bool:
        try:
            r = subprocess.run(
                ["mcporter", "--version"],
                capture_output=True, text=True, timeout=5,
            )
            return r.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return False
    @property
    def bili_available(self) -> bool:
        return self._bili_available
    @property
    def mcporter_available(self) -> bool:
        return self._mcporter_available
    def search_bilibili(self, query: str, num_results: int = 5) -> list[RawDocument]:
        docs: list[RawDocument] = []
        if not self._bili_available:
            return docs
        try:
            r = subprocess.run(
                ["bili", "search", query, "--json"],
                capture_output=True, text=True, timeout=15,
            )
            if r.returncode != 0:
                logger.debug("bili search 失败: %s", r.stderr[:200])
                return docs
            data = json.loads(r.stdout)
            results = data.get("data", []) if isinstance(data, dict) else data
            if isinstance(results, dict):
                for key in ("videos", "bangumi", "live_room", "article", "media"):
                    items = results.get(key, [])
                    for item in items[:num_results]:
                        doc = self._parse_bili_result(item, query)
                        if doc.content:
                            docs.append(doc)
            elif isinstance(results, list):
                for item in results[:num_results]:
                    doc = self._parse_bili_result(item, query)
                    if doc.content:
                        docs.append(doc)
        except (json.JSONDecodeError, subprocess.TimeoutExpired, FileNotFoundError) as e:
            logger.debug("Bilibili 搜索异常: %s", e)
        except Exception as e:
            logger.debug("Bilibili 搜索未知错误: %s", e)
        if not docs:
            docs = self._search_bili_api_fallback(query, num_results)
        return docs
    def _parse_bili_result(self, item: dict, query: str) -> RawDocument:
        title = item.get("title", "") or ""
        title = re.sub(r"<[^>]+>", "", title).strip()
        desc = item.get("description", "") or item.get("sign", "") or ""
        url = item.get("url", "") or ""
        if not url:
            aid = item.get("aid") or item.get("id", "")
            if aid:
                url = f"https://www.bilibili.com/video/av{aid}"
        bvid = item.get("bvid", "")
        if bvid:
            url = f"https://www.bilibili.com/video/BV{bvid}"
        content_parts = [p for p in [title, desc] if p]
        content = "\n".join(content_parts) if content_parts else title or query
        return RawDocument(
            url=url,
            title=title or query,
            content=content,
            source="bilibili",
        )
    def _search_bili_api_fallback(self, query: str, num_results: int) -> list[RawDocument]:
        docs: list[RawDocument] = []
        try:
            url = f"https://api.bilibili.com/x/web-interface/search/type?keyword={quote(query)}&search_type=video&page=1"
            r = requests.get(url, headers=_HEADERS, timeout=5)
            if r.status_code != 200:
                return docs
            data = r.json()
            if data.get("code") != 0:
                return docs
            for item in (data.get("data", {}).get("result", []) or [])[:num_results]:
                title = item.get("title", "")
                title = re.sub(r"<[^>]+>", "", title).strip()
                desc = item.get("description", "") or ""
                author = item.get("author", "") or ""
                bvid = item.get("bvid", "") or ""
                url = f"https://www.bilibili.com/video/BV{bvid}" if bvid else ""
                content = "\n".join(p for p in [title, desc, author] if p)
                docs.append(RawDocument(
                    url=url, title=title, content=content, source="bilibili_api",
                ))
        except Exception as e:
            logger.debug("Bilibili API 后备失败: %s", e)
        return docs
    def jina_read(self, url: str, timeout: int = 30) -> RawDocument:
        doc = RawDocument(url=url, source="jina_reader")
        try:
            jina_url = f"{_JINA_READER_BASE}/{url}"
            r = requests.get(jina_url, headers={
                "User-Agent": _HEADERS["User-Agent"],
                "Accept": "text/plain",
                "X-Return-Format": "markdown",
            }, timeout=timeout)
            if r.status_code == 200:
                doc.content = r.text
                lines = r.text.strip().split("\n")
                if lines:
                    doc.title = lines[0].strip("# ").strip()
            else:
                logger.debug("Jina Reader HTTP %d: %s", r.status_code, url)
        except requests.RequestException as e:
            logger.debug("Jina Reader 失败 %s: %s", url, e)
        return doc
    def jina_search(self, query: str, num_results: int = 3) -> list[RawDocument]:
        docs: list[RawDocument] = []
        if not self._jina_reachable():
            return docs
        try:
            r = requests.get(
                f"{_JINA_READER_BASE}/search",
                headers={
                    "User-Agent": _HEADERS["User-Agent"],
                    "Accept": "text/plain",
                    "Content-Type": "application/json",
                },
                json={"q": query, "num": num_results},
                timeout=10,
            )
            if r.status_code == 200:
                doc = RawDocument(content=r.text, source="jina_search")
                docs.append(doc)
        except Exception as e:
            logger.debug("Jina Reader 搜索失败: %s", e)
        return docs
    @staticmethod
    def _jina_reachable() -> bool:
        try:
            r = requests.get(_JINA_READER_BASE, headers=_HEADERS, timeout=3)
            return r.status_code < 500
        except requests.RequestException:
            return False
    def search_exa(self, query: str, num_results: int = 3) -> list[RawDocument]:
        docs: list[RawDocument] = []
        if not self._mcporter_available:
            return docs
        try:
            r = subprocess.run(
                ["mcporter", "call", "exa", "search", query],
                capture_output=True, text=True, timeout=8,
            )
            if r.returncode != 0:
                logger.debug("Exa 搜索失败 (exit %d): %s", r.returncode, r.stderr[:200])
                return docs
            try:
                data = json.loads(r.stdout)
            except json.JSONDecodeError:
                data = {"results": [{"title": r.stdout[:200], "url": "", "text": r.stdout[:2000]}]}
            results = data if isinstance(data, list) else data.get("results", data.get("data", []))
            for item in results[:num_results]:
                url = (item.get("url") or item.get("link") or "").strip()
                title = (item.get("title") or "").strip()
                content = (item.get("text") or item.get("content") or item.get("snippet") or "").strip()
                if title or content:
                    docs.append(RawDocument(
                        url=url, title=title, content=content or title, source="exa_search",
                    ))
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            logger.debug("Exa mcporter 异常: %s", e)
        return docs
    def search_all(self, query: str, max_per_source: int = 3) -> list[RawDocument]:
        docs: list[RawDocument] = []
        docs.extend(self.search_bilibili(query, max_per_source))
        jina_docs = self.jina_search(query, max_per_source)
        if jina_docs and jina_docs[0].content:
            for line in jina_docs[0].content.split("\n"):
                m = re.match(r"^- \[(.+?)\]\((.+?)\)", line)
                if m and len(docs) < max_per_source:
                    docs.append(RawDocument(
                        title=m.group(1), url=m.group(2),
                        content=m.group(1), source="jina_search",
                    ))
                if len(docs) >= max_per_source * 2:
                    break
        try:
            exa_docs = self.search_exa(query, max_per_source)
            docs.extend(exa_docs)
        except Exception as e:
            logger.debug("Exa 搜索不可用: %s", e)
        return docs
class Crawl4AISource:
    NAME = "crawl4ai"
    def __init__(self):
        self._crawler: Any = None
        self._available: bool | None = None
    @property
    def available(self) -> bool:
        if self._available is None:
            try:
                self._available = importlib.util.find_spec("crawl4ai") is not None
            except (ImportError, ValueError):
                self._available = False
        return self._available
    async def _search_async(self, query: str, max_results: int) -> list[RawDocument]:
        import re

        from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
        browser_cfg = BrowserConfig(headless=True, verbose=False)
        CrawlerRunConfig(cache_mode="bypass", verbose=False)
        crawler = AsyncWebCrawler(config=browser_cfg)
        await crawler.start()
        try:
            docs: list[RawDocument] = []
            result = await crawler.arun(f"https://r.jina.ai/search?q={query}&num={max_results}")
            if result.success and result.markdown:
                content = result.markdown
                for line in content.split("\n"):
                    m = re.match(r"^- \[(.+?)\]\((.+?)\)", line.strip())
                    if m:
                        title, url = m.group(1), m.group(2)
                        docs.append(RawDocument(url=url, title=title, content=title, source=self.NAME))
                        if len(docs) >= max_results:
                            break
        except Exception as e:
            logger.debug("Crawl4AI 搜索异常: %s", e)
        finally:
            with contextlib.suppress(Exception):
                await crawler.close()
        return docs
    async def _scrape_async(self, url: str) -> RawDocument:
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
        browser_cfg = BrowserConfig(headless=True, verbose=False)
        CrawlerRunConfig(cache_mode="bypass", verbose=False)
        crawler = AsyncWebCrawler(config=browser_cfg)
        await crawler.start()
        doc = RawDocument(url=url, source=self.NAME)
        try:
            result = await crawler.arun(url)
            if result.success and result.markdown:
                doc.content = result.markdown
                lines = result.markdown.split("\n")
                doc.title = lines[0].strip() if lines else url
            else:
                doc.content = ""
                doc.title = url
        except Exception as e:
            logger.warning("Crawl4AI 抓取失败 %s: %s", url, e)
        finally:
            with contextlib.suppress(Exception):
                await crawler.close()
        return doc
    def search(self, query: str, max_results: int = 5) -> list[RawDocument]:
        if not self.available:
            logger.info("Crawl4AI 未安装，该源跳过（返回空）")
            return []
        from utils.async_utils import run_async
        try:
            return run_async(self._search_async(query, max_results))
        except ImportError as e:
            logger.warning("Crawl4AI 导入失败，该源跳过: %s", e)
            return []
    def scrape(self, url: str) -> RawDocument:
        if not self.available:
            logger.info("Crawl4AI 未安装，抓取跳过（返回空文档）")
            return RawDocument(url=url, source=self.NAME)
        from utils.async_utils import run_async
        try:
            return run_async(self._scrape_async(url))
        except ImportError as e:
            logger.warning("Crawl4AI 导入失败，抓取跳过: %s", e)
            return RawDocument(url=url, source=self.NAME)
class AgentReachChannels:
    NAME = "agent_reach_channels"
    def __init__(self):
        self._channels = {}
        self._init_channels()
    def _init_channels(self):
        import os as _os
        import sys as _sys
        _ar_path = _os.environ.get("AGENT_REACH_PATH", "").strip()
        if _ar_path and _ar_path not in _sys.path:
            _sys.path.insert(0, _ar_path)
        try:
            from agent_reach.channels import ALL_CHANNELS
            for c in ALL_CHANNELS:
                self._channels[c.name] = c
        except ImportError:
            pass
    @property
    def available_channels(self) -> list[str]:
        return list(self._channels.keys())
    def read_url(self, url: str) -> RawDocument | None:
        ch = self._channels.get("web")
        if not ch:
            return None
        try:
            content = ch.read(url)
            if content:
                lines = content.strip().split(chr(10))
                title = lines[0].strip("# ").strip() if lines else ""
                return RawDocument(
                    url=url, title=title, content=content,
                    source="agent_reach_web",
                )
        except Exception as e:
            logger.debug("AgentReach WebChannel 失败 %s: %s", url, e)
        return None
    def search_bilibili(self, query: str, num: int = 5) -> list[RawDocument]:
        docs: list[RawDocument] = []
        ch = self._channels.get("bilibili")
        if not ch or not hasattr(ch, "search"):
            return docs
        try:
            results = ch.search(query, limit=num)
            for item in (results or []):
                title = getattr(item, "title", "") or (item.get("title", "") if isinstance(item, dict) else "")
                url = getattr(item, "url", "") or (item.get("url", "") if isinstance(item, dict) else "")
                content = getattr(item, "content", "") or (item.get("description", "") if isinstance(item, dict) else "")
                if isinstance(title, str):
                    title = re.sub(r"<[^>]+>", "", title).strip()
                docs.append(RawDocument(
                    url=str(url) if url else "",
                    title=str(title) if title else query,
                    content=str(content) if content else title or query,
                    source="agent_reach_bilibili",
                ))
        except Exception as e:
            logger.debug("AgentReach BilibiliChannel 失败: %s", e)
        return docs
    def _search_channel(self, channel_name: str, query: str, num: int = 3) -> list[RawDocument]:
        docs: list[RawDocument] = []
        ch = self._channels.get(channel_name)
        if not ch or not hasattr(ch, "search"):
            return docs
        try:
            results = ch.search(query, limit=num)
            for item in (results or []):
                if isinstance(item, dict):
                    title = str(item.get("title", "") or "")
                    url = str(item.get("url", "") or "")
                    content = str(item.get("content", "") or item.get("description", "") or "")
                    docs.append(RawDocument(
                        url=url, title=title or query,
                        content=content or title or query,
                        source=f"agent_reach_{channel_name}",
                    ))
                elif hasattr(item, "title"):
                    docs.append(RawDocument(
                        url=getattr(item, "url", ""),
                        title=getattr(item, "title", query),
                        content=getattr(item, "content", "") or getattr(item, "title", query),
                        source=f"agent_reach_{channel_name}",
                    ))
        except Exception as e:
            logger.debug("AgentReach %s 失败: %s", channel_name, e)
        return docs
    def search_xiaohongshu(self, query: str, num: int = 3) -> list[RawDocument]:
        return self._search_channel("xiaohongshu", query, num)
    def search_exa(self, query: str, num: int = 3) -> list[RawDocument]:
        return self._search_channel("exa_search", query, num)
    def search_youtube(self, query: str, num: int = 3) -> list[RawDocument]:
        return self._search_channel("youtube", query, num)
    def search_all(self, query: str, max_per_source: int = 2) -> list[RawDocument]:
        docs: list[RawDocument] = []
        seen: set[str] = set()
        for name in ["bilibili", "xiaohongshu", "exa_search", "youtube", "v2ex"]:
            if name not in self._channels:
                continue
            for d in (self._search_channel(name, query, max_per_source) if name != "bilibili"
                      else self.search_bilibili(query, max_per_source)):
                key = d.url or d.content[:80]
                if key and key not in seen and d.content:
                    seen.add(key)
                    docs.append(d)
        return docs
class WebPersonaEnricher:
    def __init__(self, knowledge_service=None, llm_gateway=None):
        self.knowledge_service = knowledge_service
        self.llm = llm_gateway
        self.direct = DirectScraper()
        self.crawl4ai = Crawl4AISource()
        self.agent_reach = AgentReachSource()
        self.ar_channels = AgentReachChannels()
        self._available_sources: list[str] = []
        self._detect_sources()
    def _detect_sources(self) -> None:
        self._available_sources = ["direct_scrape"]
        if self.crawl4ai.available:
            self._available_sources.append("crawl4ai")
        if self.agent_reach.bili_available:
            self._available_sources.append("bilibili (bili-cli)")
            logger.info("bili-cli: 可用")
        if self.agent_reach.mcporter_available:
            self._available_sources.append("exa (mcporter)")
            logger.info("mcporter: 可用")
        self._available_sources.append("jina_reader")
        if self.ar_channels.available_channels:
            for ch_name in self.ar_channels.available_channels[:6]:
                self._available_sources.append(f"ar_{ch_name}")
            logger.info("AgentReach channels: %s", ", ".join(self.ar_channels.available_channels))
        logger.info("可用内容源: %s", ", ".join(self._available_sources))
    def add_url(self, url: str) -> RawDocument | None:
        doc = self.direct.scrape(url)
        if doc.content and len(doc.content) > 100:
            return doc
        jina_doc = self.agent_reach.jina_read(url)
        if jina_doc.content and len(jina_doc.content) > 100:
            return jina_doc
        fc_doc = self.crawl4ai.scrape(url)
        if fc_doc.content and len(fc_doc.content) > 100:
            return fc_doc
        return doc if doc.content else None
    def add_content(self, text: str, source: str = "pipe_input") -> RawDocument:
        return RawDocument(content=text, source=source)
    def search_agent_reach(self, query: str, platform: str = "all") -> list[RawDocument]:
        docs: list[RawDocument] = []
        if platform in ("all", "bilibili"):
            docs.extend(self.agent_reach.search_bilibili(query))
        if platform in ("all", "exa"):
            docs.extend(self.agent_reach.search_exa(query))
        if platform in ("all", "jina"):
            docs.extend(self.agent_reach.jina_search(query))
        return docs
    def search_firecrawl(self, query: str, max_results: int = 5) -> list[RawDocument]:
        return self.crawl4ai.search(query, max_results)
    def search_all_sources(self, query: str, max_per_source: int = 3) -> list[RawDocument]:
        docs: list[RawDocument] = []
        seen_urls: set[str] = set()
        seen_content: set[str] = set()
        for doc in self.agent_reach.search_bilibili(query, max_per_source):
            key = doc.url or doc.content[:80]
            if key and key not in seen_urls and key not in seen_content and doc.content:
                seen_urls.add(key)
                seen_content.add(doc.content[:80])
                docs.append(doc)
        if self.crawl4ai.available:
            for doc in self.crawl4ai.search(query, max_results=max_per_source):
                key = doc.url or doc.content[:80]
                if key and key not in seen_urls and key not in seen_content and doc.content:
                    seen_urls.add(key)
                    seen_content.add(doc.content[:80])
                    docs.append(doc)
        jina_docs = self.agent_reach.jina_search(query, max_per_source)
        for doc in jina_docs:
            key = doc.url or doc.content[:80]
            if key and key not in seen_urls and key not in seen_content and doc.content:
                seen_urls.add(key)
                seen_content.add(doc.content[:80])
                docs.append(doc)
        return docs
    def enrich(
        self,
        character_id: str,
        character_name: str,
        docs: list[RawDocument] | None = None,
        search_queries: list[str] | None = None,
        max_docs: int = 3,
        interactive: bool = False,
    ) -> EnrichResult:
        start = time.time()
        result = EnrichResult(character_id=character_id, character_name=character_name)
        if interactive:
            print(f"\n🔍 处理人设素材 [{character_name}] ...")
        if docs is None:
            queries = search_queries or [q.format(name=character_name) for q in _SEARCH_QUERIES]
            docs = self._collect_docs(character_name, queries, max_docs, interactive)
        result.documents_found = len(docs)
        if not docs:
            result.errors.append("未找到文档")
            if interactive:
                print("  ⚠ 未找到文档")
            result.duration_seconds = time.time() - start
            return result
        doc_chunks = self._process_docs(docs, character_name)
        chunks_generated = sum(len(cks) for _, cks in doc_chunks)
        result.chunks_generated = chunks_generated
        result.documents_processed = len(doc_chunks)
        if self.knowledge_service and chunks_generated:
            try:
                self.knowledge_service.ensure_index(character_id)
                total_added = 0
                used_sources: set[str] = set()
                for doc, doc_ck in doc_chunks:
                    if not doc_ck:
                        continue
                    identity = doc.url or f"{character_name}:{doc.title or doc.content[:80]}"
                    key = f"web_enrich:{hashlib.sha1(identity.encode('utf-8')).hexdigest()[:12]}"
                    version = hashlib.sha1(doc.content.encode("utf-8")).hexdigest()[:16]
                    count, changed = self.knowledge_service.upsert_source(
                        character_id, key=key, kind="web_enrich",
                        version=version, chunks=doc_ck)
                    total_added += count if changed else 0
                    if doc.source:
                        used_sources.add(doc.source)
                result.chunks_added = total_added
                result.sources_used = sorted(used_sources)
                if interactive:
                    stats = self.knowledge_service.get_stats(character_id)
                    print(f"  ✅ 已写入知识库 (+{total_added} 块, 共 {stats.get('total_chunks', 0)} 块)")
            except Exception as e:  # noqa: BLE001
                result.chunks_added = 0
                result.errors.append(f"知识库写入失败: {e}")
                if interactive:
                    print(f"  ⚠ 知识库写入失败: {e}")
        result.duration_seconds = time.time() - start
        return result
    def _collect_docs(
        self,
        character_name: str,
        queries: list[str],
        max_docs: int,
        interactive: bool,
    ) -> list[RawDocument]:
        all_docs: list[RawDocument] = []
        seen: set[str] = set()
        q = queries[0] if queries else character_name
        if len(all_docs) < max_docs:
            if interactive:
                print("  📡 bili-cli (B站搜索) ...")
            for doc in self.agent_reach.search_bilibili(q, num_results=3):
                if doc.url and doc.url not in seen and len(all_docs) < max_docs:
                    seen.add(doc.url)
                    all_docs.append(doc)
                    if interactive:
                        print(f"    ✓ [B站] {doc.title[:50]}")
        if len(all_docs) < max_docs:
            if interactive:
                print("  🕷️ Crawl4AI ...")
            for doc in self.crawl4ai.search(q, max_results=3):
                if doc.url and doc.url not in seen and len(all_docs) < max_docs:
                    seen.add(doc.url)
                    all_docs.append(doc)
                    if interactive:
                        print(f"    ✓ [Crawl4AI] {doc.title[:50] or doc.url[:50]}")
        if len(all_docs) < max_docs:
            if interactive:
                print("  📖 Jina Reader ...")
            jina_docs = self.agent_reach.jina_search(q, num_results=3)
            for doc in jina_docs:
                if doc.url and doc.url not in seen and len(all_docs) < max_docs:
                    seen.add(doc.url)
                    all_docs.append(doc)
                    if interactive:
                        print(f"    ✓ [Jina] {doc.title[:50] or doc.url[:50]}")
        if len(all_docs) < max_docs:
            if interactive:
                print("  🔎 Exa (mcporter) ...")
            for doc in self.agent_reach.search_exa(q, num_results=2):
                if doc.url and doc.url not in seen and len(all_docs) < max_docs:
                    seen.add(doc.url)
                    all_docs.append(doc)
                    if interactive:
                        print(f"    ✓ [Exa] {doc.title[:50] or doc.url[:50]}")
        return all_docs
    def _process_docs(
        self,
        docs: list[RawDocument],
        character_name: str,
    ) -> list[tuple[RawDocument, list[Any]]]:
        from shisi.knowledge.retriever import KnowledgeChunk
        grouped: list[tuple[RawDocument, list[KnowledgeChunk]]] = []
        src_counter: dict[str, int] = {}
        for doc in docs:
            if not doc.content or len(doc.content) < 20:
                continue
            src_counter[doc.source] = src_counter.get(doc.source, 0) + 1
            sid = f"web_{doc.source}_{int(time.time())}_{src_counter[doc.source]}"
            doc_chunks: list[KnowledgeChunk] = []
            extracted = self._llm_extract(doc.content, character_name, doc.url)
            if extracted and len(extracted) > 10:
                doc_chunks.append(KnowledgeChunk(
                    content=extracted, source=f"web_enricher.{doc.source}", source_id=sid))
            else:
                cleaned = self._clean_content(doc.content)
                for para in cleaned.split("\n\n"):
                    para = para.strip()
                    if para and 30 < len(para) < 2000:
                        doc_chunks.append(KnowledgeChunk(
                            content=para, source=f"web_enricher.{doc.source}", source_id=sid))
            if doc.url:
                doc_chunks.append(KnowledgeChunk(
                    content=f"信息来源：{doc.url}",
                    source=f"web_enricher.{doc.source}",
                    source_id=f"{sid}_url",
                ))
            grouped.append((doc, doc_chunks))
        return grouped
    def _llm_extract(self, content: str, character_name: str, url: str) -> str:
        if not self.llm:
            return ""
        prompt = _PERSONA_EXTRACTION_PROMPT.format(name=character_name, content=content[:4000])
        try:
            if hasattr(self.llm, "chat_completion"):
                resp = self.llm.chat_completion(
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=800, temperature=0.3)
            elif hasattr(self.llm, "generate"):
                resp = self.llm.generate(prompt, max_tokens=800)
            else:
                return ""
            text = resp.get("content", "") or resp.get("text", "") if isinstance(resp, dict) else str(resp)
            return text if text and text != "无相关信息" else ""
        except Exception:
            return ""
    @staticmethod
    def _clean_content(raw: str) -> str:
        patterns = [
            r"导航\s*菜单", r"点击.*关注", r"Copyright.*", r"All Rights Reserved.*",
            r"关注我们", r"免责声明.*", r"分享到", r"举报", r"反馈",
            r"广告投放", r"关于我们", r"联系我们", r"版权声明",
            r"热门评论", r"全部评论", r"发表评论",
        ]
        text = raw
        for pat in patterns:
            text = re.sub(pat, "", text, flags=re.IGNORECASE)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()
