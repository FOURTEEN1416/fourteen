from __future__ import annotations

import contextlib
import logging
import os
from pathlib import Path
from typing import Any

from shisi.character.models import CharaCardV2
from shisi.core.models.character_aggregate import CharacterAggregate
from utils.project_paths import project_path

from .retriever import (
    BM25Retriever,
    KeywordRetriever,
    KnowledgeChunk,
    RetrievalResult,
)
from .source_store import (
    SourceStore,
    chunk_fingerprint,
    chunks_to_dicts,
    dicts_to_chunks,
)

logger = logging.getLogger("shisi.knowledge.character_knowledge_service")
_DEFAULT_INDEX_DIR = project_path("data", "knowledge")
_CARD_SOURCE_LABELS = frozenset({
    "card_name", "character_name", "personality", "personality.core_anchors",
    "description", "scenario", "creator_notes", "mes_example",
    "world_info", "world_info_constant",
})
def _bootstrap_bucket_key(chunk_source: str) -> str:
    if chunk_source.startswith("vault."):
        return "vault"
    if chunk_source.startswith("crawler_"):
        return "external"
    if chunk_source.startswith("web_enricher."):
        return f"web_enrich:boot:{chunk_source.split('.', 1)[1]}"
    return f"boot:{chunk_source}"
_QUERY_EXPANSIONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("爱好", "喜欢做", "平时做", "兴趣", "消遣"), "爱好 兴趣 习惯 消遣"),
    (("家人", "家庭", "父母", "亲人", "出身", "亲戚", "家里", "家有"), "家庭 家人 父母 亲属 出身 家世"),
    (("性格", "什么样的人", "脾气", "脾气秉性"), "性格 特质 脾气 内里 底色 为人"),
    (("是谁", "叫什么", "名字", "称呼"), "名字 称呼 身份"),
    (("朋友", "同伴", "同学"), "朋友 同学 同伴"),
    (("经历", "过去", "以前", "背景", "故事"), "经历 过去 背景 往事 早年"),
    (("能力", "擅长", "会什么", "技能"), "能力 擅长 技能 天赋 特长"),
    (("外貌", "长相", "样子", "身高", "穿着"), "外貌 长相 身高 穿着 模样"),
    (("学校", "班级", "工作", "职业"), "学校 班级 职业 工作 单位"),
    (("讨厌", "不喜欢", "害怕", "弱点"), "讨厌 害怕 弱点 禁忌"),
)
def _expand_query(query: str) -> str:
    if not query:
        return ""
    extras: list[str] = []
    for signals, expansion in _QUERY_EXPANSIONS:
        if any(s in query for s in signals):
            extras.append(expansion)
    if not extras:
        return ""
    return " ".join(dict.fromkeys(" ".join(extras).split()))
def build_character_aggregate(raw: dict[str, Any]) -> CharacterAggregate:
    from shisi.core.models.persona_profile import PersonaProfile
    return CharacterAggregate(
        id=str(raw.get("id") or "").strip() or "default",
        name=(raw.get("name") or "未命名").strip() or "未命名",
        description=raw.get("description", "") or "",
        personality_text=raw.get("personality_text", "") or "",
        scenario=raw.get("scenario", "") or "",
        creator_notes=raw.get("creator_notes", "") or "",
        persona=PersonaProfile(core_anchors=raw.get("core_anchors", []) or []),
        source_data=raw,
    )
class CharacterKnowledgeService:
    def __init__(self, use_bm25: bool = True, index_dir: str | Path | None = None,
                 source_store: SourceStore | None = None):
        self._use_bm25 = use_bm25
        self._retrievers: dict[str, KeywordRetriever | BM25Retriever] = {}
        self._chunk_counts: dict[str, int] = {}
        self._index_mtimes: dict[str, int] = {}
        self._index_versions: dict[str, int] = {}
        self._index_dir = Path(index_dir) if index_dir else _DEFAULT_INDEX_DIR
        self._source_store = source_store or SourceStore(self._index_dir / "sources")
    def _index_path(self, character_id: str) -> Path:
        return self._index_dir / f"{character_id}.json"
    def _disk_mtime(self, character_id: str) -> int:
        try:
            return self._index_path(character_id).stat().st_mtime_ns
        except OSError:
            return 0
    def save_index(self, character_id: str) -> None:
        retriever = self._retrievers.get(character_id)
        if not retriever or not isinstance(retriever, BM25Retriever):
            return
        path = self._index_path(character_id)
        retriever.save(path, sources_version=self._index_versions.get(character_id, 0))
        try:
            self._index_mtimes[character_id] = path.stat().st_mtime_ns
        except OSError:
            self._index_mtimes.pop(character_id, None)
        logger.info("BM25 索引已保存: %s (%d 块, sources_version=%s)",
                    path, self._chunk_counts.get(character_id, 0),
                    self._index_versions.get(character_id, 0))
    def load_index(self, character_id: str) -> bool:
        path = self._index_path(character_id)
        if not path.exists():
            return False
        try:
            retriever = BM25Retriever.from_file(path)
            self._retrievers[character_id] = retriever
            self._chunk_counts[character_id] = len(retriever._chunks)  # type: ignore[attr-defined]
            self._index_versions[character_id] = int(getattr(retriever, "sources_version", 0))
            self._index_mtimes[character_id] = path.stat().st_mtime_ns
            logger.info("BM25 索引已加载: %s (%d 块)", path, self._chunk_counts[character_id])
            return True
        except Exception as e:
            logger.warning("BM25 索引加载失败，将重新构建: %s — %s", path, e)
            return False
    def _try_load_fresh(self, character_id: str, sources_version: int) -> bool:
        path = self._index_path(character_id)
        if not path.exists():
            return False
        try:
            retriever = BM25Retriever.from_file(path)
        except Exception as e:  # noqa: BLE001
            logger.warning("BM25 索引加载失败，将派生重建: %s — %s", path, e)
            return False
        if int(getattr(retriever, "sources_version", 0)) != int(sources_version):
            return False
        self._retrievers[character_id] = retriever
        self._chunk_counts[character_id] = len(retriever._chunks)  # type: ignore[attr-defined]
        self._index_versions[character_id] = int(sources_version)
        with contextlib.suppress(OSError):
            self._index_mtimes[character_id] = path.stat().st_mtime_ns
        return True
    def _drop_memory(self, character_id: str) -> None:
        self._retrievers.pop(character_id, None)
        self._chunk_counts.pop(character_id, None)
        self._index_mtimes.pop(character_id, None)
        self._index_versions.pop(character_id, None)
    @staticmethod
    def _bump(store_data: dict[str, Any]) -> None:
        store_data["version"] = int(store_data.get("version", 0)) + 1
    def _rebuild_from_store_locked(self, character_id: str, store_data: dict[str, Any]) -> None:
        sources: dict[str, Any] = store_data.get("sources", {})
        chunks: list[KnowledgeChunk] = []
        card = sources.get("card")
        if card:
            chunks.extend(dicts_to_chunks(card.get("chunks", [])))
        for key in sorted(k for k in sources if k != "card"):
            chunks.extend(dicts_to_chunks(sources[key].get("chunks", [])))
        retriever = BM25Retriever() if self._use_bm25 else KeywordRetriever()
        retriever.index(chunks)
        self._retrievers[character_id] = retriever
        self._chunk_counts[character_id] = len(chunks)
        self._index_versions[character_id] = int(store_data.get("version", 0))
        self.save_index(character_id)
        logger.info("知识索引已从源存储派生重建: %s → %d 块 (sources_version=%s)",
                    character_id, len(chunks), store_data.get("version", 0))
    def _ensure_fresh_locked(self, character_id: str, store_data: dict[str, Any]) -> None:
        version = int(store_data.get("version", 0))
        if character_id in self._retrievers and self._index_versions.get(character_id) == version:
            return
        if self._try_load_fresh(character_id, version):
            return
        self._rebuild_from_store_locked(character_id, store_data)
    def _maybe_bootstrap(self, character_id: str) -> None:
        if self._source_store.exists(character_id):
            return
        if self._index_path(character_id).exists():
            self._bootstrap_store_from_index(character_id)
    def _bootstrap_store_from_index(self, character_id: str) -> bool:
        path = self._index_path(character_id)
        try:
            retriever = BM25Retriever.from_file(path)
        except Exception as e:  # noqa: BLE001
            logger.warning("自举迁移失败（索引不可读），保持原状: %s — %s", path, e)
            return False
        card_items: list[dict[str, str]] = []
        ext_buckets: dict[str, list[dict[str, str]]] = {}
        for c in retriever._chunks:  # type: ignore[attr-defined]
            item = {"content": c.content, "source": c.source, "source_id": c.source_id}
            if c.source in _CARD_SOURCE_LABELS:
                card_items.append(item)
            else:
                ext_buckets.setdefault(_bootstrap_bucket_key(c.source), []).append(item)
        with self._source_store.transaction(character_id, create=True) as data:
            if data.get("sources"):
                return True
            sources: dict[str, Any] = data.setdefault("sources", {})
            if card_items:
                fp = chunk_fingerprint(dicts_to_chunks(card_items))
                sources["card"] = {"kind": "card", "version": fp, "chunks": card_items}
            for key, items in sorted(ext_buckets.items()):
                sources[key] = {"kind": "external", "version": "bootstrap", "chunks": items}
            self._bump(data)
            self._rebuild_from_store_locked(character_id, data)
        logger.info("自举迁移完成: %s ← 派生索引恢复源存储 (%d 卡块 + %d 外部块/%d 桶)",
                    character_id, len(card_items),
                    sum(len(v) for v in ext_buckets.values()), len(ext_buckets))
        return True
    def ensure_index(self, character_id: str, card: CharaCardV2 | None = None,
                     character: CharacterAggregate | None = None) -> bool:
        if not character_id:
            return False
        store = self._source_store
        self._maybe_bootstrap(character_id)
        store_exists = store.exists(character_id)
        sv = store.version(character_id) if store_exists else 0
        if character_id in self._retrievers:
            disk_mtime = self._disk_mtime(character_id)
            version_fresh = self._index_versions.get(character_id, 0) == sv
            mtime_fresh = not (disk_mtime and disk_mtime != self._index_mtimes.get(character_id))
            if version_fresh and mtime_fresh:
                return True
            logger.info("索引落后于源存储或磁盘被外部更新，丢弃内存缓存: %s", character_id)
            self._drop_memory(character_id)
        if self._try_load_fresh(character_id, sv):
            return True
        if not store_exists and card is None and character is None:
            return False
        with store.transaction(character_id, create=True) as data:
            if self._try_load_fresh(character_id, int(data.get("version", 0))):
                return True
            if character is not None or card is not None:
                chunks = (
                    self._extract_from_character(character) if character is not None
                    else self._extract_from_card(card)
                )
                fp = chunk_fingerprint(chunks)
                items = chunks_to_dicts(chunks)
                sources: dict[str, Any] = data.setdefault("sources", {})
                cur = sources.get("card")
                if cur is None or cur.get("version") != fp or cur.get("chunks") != items:
                    sources["card"] = {"kind": "card", "version": fp, "chunks": items}
                    self._bump(data)
            self._rebuild_from_store_locked(character_id, data)
        return True
    def index_character(self, character_id: str, character: CharacterAggregate) -> None:
        chunks = self._extract_from_character(character)
        items = chunks_to_dicts(chunks)
        fp = chunk_fingerprint(chunks)
        self._maybe_bootstrap(character_id)
        with self._source_store.transaction(character_id, create=True) as data:
            sources: dict[str, Any] = data.setdefault("sources", {})
            cur = sources.get("card")
            if cur and cur.get("version") == fp and cur.get("chunks") == items:
                self._ensure_fresh_locked(character_id, data)
            else:
                sources["card"] = {"kind": "card", "version": fp, "chunks": items}
                self._bump(data)
                self._rebuild_from_store_locked(character_id, data)
        logger.info("角色知识索引完成: %s → %d 知识块", character_id,
                    self._chunk_counts.get(character_id, 0))
    def index_from_card(self, character_id: str, card: CharaCardV2) -> None:
        chunks = self._extract_from_card(card)
        items = chunks_to_dicts(chunks)
        fp = chunk_fingerprint(chunks)
        self._maybe_bootstrap(character_id)
        with self._source_store.transaction(character_id, create=True) as data:
            sources: dict[str, Any] = data.setdefault("sources", {})
            cur = sources.get("card")
            if cur and cur.get("version") == fp and cur.get("chunks") == items:
                self._ensure_fresh_locked(character_id, data)
            else:
                sources["card"] = {"kind": "card", "version": fp, "chunks": items}
                self._bump(data)
                self._rebuild_from_store_locked(character_id, data)
        logger.info("角色知识索引完成(卡): %s → %d 知识块", character_id,
                    self._chunk_counts.get(character_id, 0))
    def refresh_card_source(self, character_id: str, raw: dict[str, Any] | None = None,
                            character: CharacterAggregate | None = None) -> tuple[int, bool]:
        if character is None:
            if raw is None:
                raise ValueError("refresh_card_source 需要 raw 或 character 之一")
            character = build_character_aggregate(raw)
        chunks = self._extract_from_character(character)
        items = chunks_to_dicts(chunks)
        fp = chunk_fingerprint(chunks)
        with self._source_store.transaction(character_id, create=True) as data:
            sources: dict[str, Any] = data.setdefault("sources", {})
            cur = sources.get("card")
            if cur and cur.get("version") == fp and cur.get("chunks") == items:
                self._ensure_fresh_locked(character_id, data)
                return len(items), False
            sources["card"] = {"kind": "card", "version": fp, "chunks": items}
            self._bump(data)
            self._rebuild_from_store_locked(character_id, data)
            return len(items), True
    def upsert_source(self, character_id: str, key: str, kind: str, version: str,
                      chunks: list[KnowledgeChunk]) -> tuple[int, bool]:
        items = chunks_to_dicts(chunks)
        with self._source_store.transaction(character_id, create=True) as data:
            sources: dict[str, Any] = data.setdefault("sources", {})
            cur = sources.get(key)
            if cur and cur.get("version") == version and cur.get("chunks") == items:
                self._ensure_fresh_locked(character_id, data)
                return len(items), False
            sources[key] = {"kind": kind, "version": version, "chunks": items}
            self._bump(data)
            self._rebuild_from_store_locked(character_id, data)
            return len(items), True
    def remove_source(self, character_id: str, key: str) -> int:
        if not self._source_store.exists(character_id):
            return 0
        with self._source_store.transaction(character_id) as data:
            sources: dict[str, Any] = data.get("sources", {})
            src = sources.pop(key, None)
            if not src:
                return 0
            self._bump(data)
            self._rebuild_from_store_locked(character_id, data)
            return len(src.get("chunks", []))
    def forget(self, character_id: str) -> None:
        self._drop_memory(character_id)
        try:
            self._index_path(character_id).unlink(missing_ok=True)
        except OSError as e:  # noqa: BLE001
            logger.warning("删除索引文件失败 %s: %s", character_id, e)
        self._source_store.delete(character_id)
        logger.info("角色知识索引与源存储已清除: %s", character_id)
    def search(self, character_id: str, query: str, top_k: int = 3) -> RetrievalResult:
        retriever = self._retrievers.get(character_id)
        if not retriever:
            return RetrievalResult()
        expanded = _expand_query(query)
        if not expanded:
            return retriever.search(query, top_k=top_k)
        ext = list(retriever.search(expanded, top_k=top_k).chunks)
        base = list(retriever.search(query, top_k=top_k).chunks)
        seen: set[str] = set()
        merged: list[Any] = []
        for i in range(max(len(ext), len(base))):
            for chunk in (ext[i] if i < len(ext) else None,
                          base[i] if i < len(base) else None):
                if chunk is None:
                    continue
                key = (chunk.content or "").strip()
                if key and key not in seen:
                    seen.add(key)
                    merged.append(chunk)
        return RetrievalResult(chunks=merged[:top_k], ranked=True)
    def _constant_chunks(self, character_id: str) -> list[KnowledgeChunk]:
        retriever = self._retrievers.get(character_id)
        if retriever is None:
            return []
        return [c for c in getattr(retriever, "_chunks", [])  # type: ignore[attr-defined]
                if c.source == "world_info_constant"]
    def get_knowledge_context(
        self,
        character_id: str,
        query: str,
        top_k: int = 3,
        exclude_sources: set[str] | None = None,
    ) -> str:
        try:
            self.ensure_index(character_id)
        except Exception as e:  # noqa: BLE001
            logger.debug("ensure_index 失败（非阻塞）: %s — %s", character_id, e)
        result = self.search(character_id, query, top_k=top_k)
        if exclude_sources:
            result.chunks = [c for c in result.chunks if c.source not in exclude_sources]
        constants = [c for c in self._constant_chunks(character_id)
                     if not exclude_sources or c.source not in exclude_sources]
        if constants:
            seen: set[str] = set()
            merged: list[KnowledgeChunk] = []
            for c in constants + list(result.chunks):
                key = (c.content or "").strip()
                if key and key not in seen:
                    seen.add(key)
                    merged.append(c)
            context = RetrievalResult(
                chunks=merged, total_chunks=result.total_chunks, ranked=True,
            ).to_prompt_context(k=len(merged))
        else:
            context = result.to_prompt_context(k=top_k)
        return context
    def has_index(self, character_id: str) -> bool:
        return character_id in self._retrievers
    def get_stats(self, character_id: str) -> dict[str, Any]:
        return {
            "indexed": character_id in self._retrievers,
            "total_chunks": self._chunk_counts.get(character_id, 0),
            "retriever_type": "bm25" if self._use_bm25 else "keyword",
        }
    def clear(self, character_id: str | None = None) -> None:
        if character_id:
            self._drop_memory(character_id)
        else:
            self._retrievers.clear()
            self._chunk_counts.clear()
            self._index_mtimes.clear()
            self._index_versions.clear()
    def add_knowledge_chunks(self, character_id: str, chunks: list[KnowledgeChunk]) -> int:
        if not chunks:
            return 0
        import hashlib
        prepared: list[KnowledgeChunk] = []
        for c in chunks:
            sid = c.source_id or f"ext_{hashlib.sha1(c.content.encode('utf-8')).hexdigest()[:12]}"
            prepared.append(KnowledgeChunk(content=c.content, source=c.source, source_id=sid))
        with self._source_store.transaction(character_id, create=True) as data:
            sources: dict[str, Any] = data.setdefault("sources", {})
            src = sources.setdefault("external", {"kind": "external", "version": "1", "chunks": []})
            existing = {item.get("source_id") for item in src.get("chunks", []) if isinstance(item, dict)}
            new_items = [chunks_to_dicts([c])[0] for c in prepared if c.source_id not in existing]
            if not new_items:
                self._ensure_fresh_locked(character_id, data)
                return 0
            src["chunks"] = list(src.get("chunks", [])) + new_items
            self._bump(data)
            self._rebuild_from_store_locked(character_id, data)
            return len(new_items)
    def _extract_from_character(self, character: CharacterAggregate) -> list[KnowledgeChunk]:
        chunks: list[KnowledgeChunk] = []
        source_data = character.source_data or {}
        if character.name:
            chunks.append(KnowledgeChunk(
                content=f"她的名字是{character.name}，你可以称呼她{character.name}。",
                source="character_name",
            ))
        if character.persona.core_anchors:
            for i, anchor in enumerate(character.persona.core_anchors):
                if anchor.strip():
                    chunks.append(KnowledgeChunk(
                        content=anchor.strip(),
                        source="personality.core_anchors",
                        source_id=f"anchor_{i}",
                    ))
        if character.description:
            for i, paragraph in enumerate(self._split_paragraphs(character.description)):
                chunks.append(KnowledgeChunk(
                    content=paragraph,
                    source="description",
                    source_id=f"desc_{i}",
                ))
        personality_text = (
            getattr(character, "personality_text", "")
            or source_data.get("personality", "")
            or source_data.get("data", {}).get("personality", "")
        )
        if not isinstance(personality_text, str):
            personality_text = ""
        if personality_text:
            for i, paragraph in enumerate(self._split_paragraphs(personality_text)):
                if paragraph.strip() and len(paragraph) > 10:
                    chunks.append(KnowledgeChunk(
                        content=paragraph.strip(),
                        source="personality",
                        source_id=f"personality_{i}",
                    ))
        scenario = (
            getattr(character, "scenario", "")
            or source_data.get("scenario", "")
            or source_data.get("data", {}).get("scenario", "")
        )
        if scenario:
            chunks.append(KnowledgeChunk(
                content=scenario,
                source="scenario",
            ))
        creator_notes = (
            getattr(character, "creator_notes", "")
            or source_data.get("creator_notes", "")
            or source_data.get("data", {}).get("creator_notes", "")
        )
        if creator_notes:
            for i, section in enumerate(self._split_sections(creator_notes)):
                if section.strip() and len(section) > 20:
                    chunks.append(KnowledgeChunk(
                        content=section.strip(),
                        source="creator_notes",
                        source_id=f"note_{i}",
                    ))
        mes_example = source_data.get("mes_example", "") or source_data.get("data", {}).get("mes_example", "")
        if mes_example:
            chunks.append(KnowledgeChunk(
                content=mes_example,
                source="mes_example",
            ))
        return chunks
    def _extract_from_card(self, card: CharaCardV2) -> list[KnowledgeChunk]:
        chunks: list[KnowledgeChunk] = []
        data = card.data
        if data.name:
            chunks.append(KnowledgeChunk(
                content=f"她的名字是{data.name}，你可以称呼她{data.name}。",
                source="card_name",
            ))
        if data.personality:
            for i, paragraph in enumerate(self._split_paragraphs(data.personality)):
                if paragraph.strip() and len(paragraph) > 10:
                    chunks.append(KnowledgeChunk(
                        content=paragraph.strip(),
                        source="personality",
                        source_id=f"personality_{i}",
                    ))
        if data.scenario:
            chunks.append(KnowledgeChunk(
                content=data.scenario,
                source="scenario",
            ))
        if data.creator_notes:
            for i, section in enumerate(self._split_sections(data.creator_notes)):
                if section.strip() and len(section) > 20:
                    chunks.append(KnowledgeChunk(
                        content=section.strip(),
                        source="creator_notes",
                        source_id=f"note_{i}",
                    ))
        if data.character_book:
            for entry in data.character_book.entries:
                if entry.enabled and entry.content.strip():
                    chunks.append(KnowledgeChunk(
                        content=entry.content.strip(),
                        source="world_info_constant" if entry.constant else "world_info",
                        source_id=f"world_{entry.id}",
                    ))
        if data.mes_example:
            chunks.append(KnowledgeChunk(
                content=data.mes_example,
                source="mes_example",
            ))
        if data.description:
            for i, paragraph in enumerate(self._split_paragraphs(data.description)):
                chunks.append(KnowledgeChunk(
                    content=paragraph,
                    source="description",
                    source_id=f"desc_{i}",
                ))
        return chunks
    @staticmethod
    def _split_paragraphs(text: str, max_len: int = 500) -> list[str]:
        paragraphs = []
        for para in text.split("\n"):
            para = para.strip()
            if not para:
                continue
            if len(para) <= max_len:
                paragraphs.append(para)
            else:
                import re
                sentences = re.split(r'(?<=[。！？!?])', para)
                current = ""
                for sent in sentences:
                    if not sent.strip():
                        continue
                    if len(current) + len(sent) < max_len:
                        current += sent
                    else:
                        if current:
                            paragraphs.append(current.strip())
                        current = sent
                if current:
                    paragraphs.append(current.strip())
        return paragraphs
    @staticmethod
    def _split_sections(text: str, min_len: int = 30) -> list[str]:
        import re
        parts = re.split(r'\n(?:[\d]+[.、．]\s*)', text)
        result = []
        for part in parts:
            part = part.strip()
            if part and len(part) >= min_len:
                result.append(part)
        if not result:
            result = [p.strip() for p in text.split("\n") if p.strip() and len(p.strip()) >= min_len]
        return result
_knowledge_service: CharacterKnowledgeService | None = None
def get_knowledge_service() -> CharacterKnowledgeService:
    global _knowledge_service
    if _knowledge_service is None:
        env_dir = os.environ.get("AI_GF_KNOWLEDGE_INDEX_DIR", "").strip()
        _knowledge_service = CharacterKnowledgeService(
            use_bm25=True, index_dir=env_dir or None)
    return _knowledge_service
