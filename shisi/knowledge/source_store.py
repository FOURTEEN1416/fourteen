from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from utils.project_paths import project_path

from .retriever import KnowledgeChunk

logger = logging.getLogger("shisi.knowledge.source_store")
_DEFAULT_ROOT = project_path("data", "knowledge", "sources")
_process_locks: dict[str, threading.Lock] = {}
_process_locks_guard = threading.Lock()
def _lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _process_locks_guard:
        lock = _process_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _process_locks[key] = lock
        return lock
@contextmanager
def _file_lock(target: Path) -> Iterator[None]:
    lock_path = target.with_name(target.name + ".lock")
    fd: int | None = None
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
    except OSError as e:  # noqa: BLE001
        logger.warning("打开知识源锁失败 %s: %s", lock_path, e)
        fd = None
    if fd is None:
        yield
        return
    try:
        try:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
        except ImportError:
            pass
        yield
    finally:
        with contextlib.suppress(ImportError, OSError):
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            os.close(fd)
def chunk_fingerprint(chunks: list[KnowledgeChunk]) -> str:
    canonical = json.dumps(
        [(c.source, c.source_id, c.content) for c in chunks],
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]
def chunks_to_dicts(chunks: list[KnowledgeChunk]) -> list[dict[str, str]]:
    return [{"content": c.content, "source": c.source, "source_id": c.source_id}
            for c in chunks]
def dicts_to_chunks(items: list[dict[str, Any]]) -> list[KnowledgeChunk]:
    return [KnowledgeChunk(
        content=str(d.get("content", "")),
        source=str(d.get("source", "")),
        source_id=str(d.get("source_id", "")),
    ) for d in items if isinstance(d, dict)]
def safe_cid(character_id: str) -> str:
    cid = (character_id or "").strip()
    if not cid or cid in (".", "..") or "/" in cid or "\\" in cid:
        raise ValueError(f"非法角色 id: {character_id!r}")
    return cid
class SourceStore:
    def __init__(self, root: str | Path | None = None):
        self._root = Path(root) if root else _DEFAULT_ROOT
        self._version_cache: dict[str, tuple[int, int]] = {}
        self._cache_guard = threading.Lock()
    @property
    def root(self) -> Path:
        return self._root
    def _path(self, character_id: str) -> Path:
        return self._root / f"{safe_cid(character_id)}.json"
    def exists(self, character_id: str) -> bool:
        try:
            return self._path(character_id).exists()
        except ValueError:
            return False
    def read(self, character_id: str) -> dict[str, Any]:
        empty: dict[str, Any] = {"version": 0, "sources": {}}
        try:
            p = self._path(character_id)
        except ValueError:
            return empty
        try:
            if not p.exists():
                return empty
            data = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("sources"), dict):
                logger.warning("知识源文件损坏，按空处理: %s", p)
                return empty
            data.setdefault("version", 0)
            return data
        except Exception as e:  # noqa: BLE001
            logger.warning("读取知识源失败 %s: %s", p, e)
            return empty
    def version(self, character_id: str) -> int:
        try:
            p = self._path(character_id)
        except ValueError:
            return 0
        try:
            mtime = p.stat().st_mtime_ns
        except OSError:
            with self._cache_guard:
                self._version_cache.pop(character_id, None)
            return 0
        with self._cache_guard:
            cached = self._version_cache.get(character_id)
        if cached and cached[0] == mtime:
            return cached[1]
        data = self.read(character_id)
        version = int(data.get("version", 0))
        with self._cache_guard:
            self._version_cache[character_id] = (mtime, version)
        return version
    def all_chunks(self, character_id: str, *, exclude_keys: set[str] | None = None) -> list[KnowledgeChunk]:
        data = self.read(character_id)
        sources: dict[str, Any] = data.get("sources", {})
        chunks: list[KnowledgeChunk] = []
        ordered = sorted(sources.keys(), key=lambda k: (k != "card", k))
        for key in ordered:
            if exclude_keys and key in exclude_keys:
                continue
            chunks.extend(dicts_to_chunks(sources[key].get("chunks", [])))
        return chunks
    def sources_meta(self, character_id: str) -> dict[str, dict[str, Any]]:
        data = self.read(character_id)
        return {
            key: {"kind": src.get("kind", ""), "version": src.get("version", ""),
                  "chunk_count": len(src.get("chunks", []))}
            for key, src in data.get("sources", {}).items()
        }
    @contextmanager
    def transaction(self, character_id: str, *, create: bool = False) -> Iterator[dict[str, Any]]:
        try:
            p = self._path(character_id)
        except ValueError as e:
            raise ValueError(str(e)) from e
        if not create and not p.exists():
            raise FileNotFoundError(f"知识源不存在: {character_id}")
        with _lock_for(p), _file_lock(p):
            data = self.read(character_id)
            before = json.dumps(data, ensure_ascii=False, sort_keys=True)
            before_version = int(data.get("version", 0))
            yield data
            after = json.dumps(data, ensure_ascii=False, sort_keys=True)
            if after != before:
                if int(data.get("version", 0)) == before_version:
                    data["version"] = before_version + 1
                self._atomic_write(p, data)
            try:
                mtime = p.stat().st_mtime_ns
            except OSError:
                mtime = 0
            with self._cache_guard:
                self._version_cache[character_id] = (mtime, int(data.get("version", 0)))
    def upsert_source(self, character_id: str, key: str, kind: str, version: str,
                      chunks: list[KnowledgeChunk]) -> tuple[int, bool]:
        items = chunks_to_dicts(chunks)
        with self.transaction(character_id, create=True) as data:
            sources: dict[str, Any] = data.setdefault("sources", {})
            cur = sources.get(key)
            if cur and cur.get("version") == version and cur.get("chunks") == items:
                return len(items), False
            sources[key] = {"kind": kind, "version": version, "chunks": items}
            return len(items), True
    def remove_source(self, character_id: str, key: str) -> int:
        with self.transaction(character_id) as data:
            sources: dict[str, Any] = data.get("sources", {})
            src = sources.pop(key, None)
            return len(src.get("chunks", [])) if src else 0
    def delete(self, character_id: str) -> None:
        with contextlib.suppress(ValueError):
            p = self._path(character_id)
            for f in (p, p.with_name(p.name + ".lock"), p.with_name(p.name + ".tmp")):
                with contextlib.suppress(OSError):
                    f.unlink(missing_ok=True)
        with self._cache_guard:
            self._version_cache.pop(character_id, None)
    @staticmethod
    def _atomic_write(p: Path, data: dict[str, Any]) -> None:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
_default_store: SourceStore | None = None
def default_source_store() -> SourceStore:
    global _default_store
    if _default_store is None:
        _default_store = SourceStore()
    return _default_store
def mark_dirty_callable(store: SourceStore, character_id: str) -> Callable[[], None]:
    def _mark() -> None:
        with store._cache_guard:
            store._version_cache.pop(character_id, None)
    return _mark
