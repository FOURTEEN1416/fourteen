from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("vector_memory")
class VectorScopeError(Exception):
    pass
_SCOPE_OWNER_KEYS = {"user_key", "session_id"}
def _scope_guard_enabled() -> bool:
    return os.environ.get("VECTOR_SCOPE_GUARD", "1").strip().lower() not in (
        "0", "false", "off",
    )
def _where_has_owner_key(where: Any) -> bool:
    if not isinstance(where, dict):
        return False
    for key, value in where.items():
        if key in _SCOPE_OWNER_KEYS:
            return True
        if key in ("$and", "$or") and isinstance(value, list):
            hits = [_where_has_owner_key(sub) for sub in value if isinstance(sub, dict)]
            if hits and (any(hits) if key == "$and" else all(hits)):
                return True
    return False
try:
    import chromadb
    from chromadb.api.models.Collection import Collection
    from chromadb.utils import embedding_functions
    HAS_CHROMADB = True
except ImportError:
    HAS_CHROMADB = False
    Collection = Any  # type: ignore
_silence_once: bool = False
_silence_lock = threading.Lock()
_embedding_function: Any | None = None
_embedding_lock = threading.Lock()
@contextlib.contextmanager
def _silence_stdout():
    global _silence_once
    if _silence_once:
        yield
        return
    with _silence_lock:
        if _silence_once:
            yield
            return
        _silence_once = True
    with _do_silence_stdout():
        yield
@contextlib.contextmanager
def _do_silence_stdout():
    devnull_path = "nul" if os.name == "nt" else os.devnull
    import sys
    sys.stdout.flush()
    sys.stderr.flush()
    saved_fd1 = os.dup(1)
    saved_fd2 = os.dup(2)
    d1 = os.open(devnull_path, os.O_WRONLY)
    d2 = os.open(devnull_path, os.O_WRONLY)
    os.dup2(d1, 1)
    os.dup2(d2, 2)
    os.close(d1)
    os.close(d2)
    saved_stdout_file = sys.stdout
    saved_stderr_file = sys.stderr
    try:
        with contextlib.ExitStack() as stack:
            devnull_out = stack.enter_context(open(devnull_path, "w"))
            devnull_err = stack.enter_context(open(devnull_path, "w"))
            sys.stdout = devnull_out
            sys.stderr = devnull_err
            yield
    finally:
        sys.stdout = saved_stdout_file
        sys.stderr = saved_stderr_file
        if saved_fd1 is not None:
            os.dup2(saved_fd1, 1)
            os.close(saved_fd1)
        if saved_fd2 is not None:
            os.dup2(saved_fd2, 2)
            os.close(saved_fd2)
def _run_async(coro):
    from utils.async_utils import run_async
    return run_async(coro)
def _get_default_embedding_function() -> Any:
    global _embedding_function
    if _embedding_function is not None:
        return _embedding_function
    with _embedding_lock:
        if _embedding_function is not None:
            return _embedding_function
        with _silence_stdout():
            _embedding_function = embedding_functions.DefaultEmbeddingFunction()
        return _embedding_function
class VectorMemory:
    COLLECTIONS = ["chat_history", "user_facts", "emotion_logs", "episodic_memory", "semantic_knowledge"]
    _instances: dict[str, VectorMemory] = {}
    _instance_lock = threading.Lock()
    def __new__(cls, chroma_path: str = "./data/chroma_db") -> VectorMemory:
        abs_path = os.path.abspath(chroma_path)
        if abs_path in cls._instances:
            return cls._instances[abs_path]
        with cls._instance_lock:
            if abs_path in cls._instances:
                return cls._instances[abs_path]
            instance = super().__new__(cls)
            cls._instances[abs_path] = instance
            return instance
    def __init__(self, chroma_path: str = "./data/chroma_db"):
        if getattr(self, "_initialized", False):
            return
        self.chroma_path = os.path.abspath(chroma_path)
        self._collections: dict[str, Any] = {
            name: None for name in self.COLLECTIONS
        }
        if HAS_CHROMADB:
            self._init()
        else:
            logger.warning("chromadb not installed, VectorMemory runs in fallback mode")
        self._initialized = True
    def _init(self) -> None:
        try:
            os.makedirs(self.chroma_path, exist_ok=True)
            client = chromadb.PersistentClient(path=self.chroma_path)
            ef = _get_default_embedding_function()
            for name in self.COLLECTIONS:
                try:
                    self._collections[name] = client.get_or_create_collection(
                        name=name,
                        embedding_function=ef,  # type: ignore
                    )
                except Exception as e:  # noqa: BLE001
                    logger.warning("Failed to init collection '%s': %s", name, e)
            logger.info("VectorMemory ready: %s", self.chroma_path)
        except BaseException as e:  # noqa: BLE001
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            logger.error("ChromaDB init failed: %s", e)
    @staticmethod
    def document_id(kind: str, text: str, metadata: dict | None = None) -> str:
        meta = metadata or {}
        source = [kind, text, *[str(meta.get(k) or "") for k in
                  ("session_id", "user_key", "character_id", "turn_id", "episode_id", "insight_id", "type")]]
        digest = hashlib.sha256(json.dumps(source, ensure_ascii=False).encode("utf-8")).hexdigest()
        return f"{kind}_{digest}"
    async def store_chat(self, user_msg: str, reply: str, metadata: dict | None = None) -> str | None:
        coll = self._collections.get("chat_history")
        if coll is None:
            return None
        doc = f"User: {user_msg}\nAssistant: {reply}"
        meta = {
            "timestamp": datetime.now(tz=timezone.utc).isoformat(),
            "type": "chat",
            "user_msg_len": len(user_msg),
            "reply_len": len(reply),
        }
        if metadata:
            meta.update(metadata)
        doc_id = self.document_id("chat", doc, meta)
        try:
            await asyncio.to_thread(coll.add, documents=[doc], metadatas=[meta], ids=[doc_id])
            return doc_id
        except Exception as e:  # noqa: BLE001
            logger.warning("store_chat failed: %s", e)
            return None
    def store_chat_sync(self, user_msg: str, reply: str, metadata: dict | None = None) -> str | None:
        return _run_async(self.store_chat(user_msg, reply, metadata))  # type: ignore[no-any-return]
    async def search_chats(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        return await self._search("chat_history", query, top_k)
    def search_chats_sync(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        return _run_async(self.search_chats(query, top_k))  # type: ignore[no-any-return]
    async def store_fact(self, fact: str, category: str = "general",
                         confidence: float = 0.5, user_key: str = "") -> str | None:
        coll = self._collections.get("user_facts")
        if coll is None:
            return None
        doc_id = self.document_id("fact", fact, {"user_key": user_key})
        meta = {
            "timestamp": datetime.now(tz=timezone.utc).isoformat(),
            "category": category,
            "confidence": confidence,
            "user_key": user_key or "",
        }
        try:
            await asyncio.to_thread(coll.add, documents=[fact], metadatas=[meta], ids=[doc_id])
            return doc_id
        except Exception as e:  # noqa: BLE001
            logger.warning("store_fact failed: %s", e)
            return None
    def store_fact_sync(self, fact: str, category: str = "general",
                        confidence: float = 0.5, user_key: str = "") -> str | None:
        return _run_async(self.store_fact(fact, category, confidence, user_key))  # type: ignore[no-any-return]
    async def add_batch(self, documents: list[str], metadatas: list[dict[str, Any]],
                  ids: list[str], collection: str = "user_facts") -> bool:
        if len(documents) != len(metadatas) or len(documents) != len(ids):
            logger.error("add_batch: documents/metadatas/ids length mismatch")
            return False
        coll = self._collections.get(collection)
        if coll is None:
            return False
        try:
            await asyncio.to_thread(coll.add, documents=documents, metadatas=metadatas, ids=ids)
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("add_batch failed: %s", e)
            return False
    def add_batch_sync(self, documents: list[str], metadatas: list[dict[str, Any]],
                  ids: list[str], collection: str = "user_facts") -> bool:
        return _run_async(self.add_batch(documents, metadatas, ids, collection))  # type: ignore[no-any-return]
    async def search_facts(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        return await self._search("user_facts", query, top_k)
    def search_facts_sync(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        return _run_async(self.search_facts(query, top_k))  # type: ignore[no-any-return]
    async def get_all_facts(self) -> list[str]:
        coll = self._collections.get("user_facts")
        if coll is None:
            return []
        try:
            results = await asyncio.to_thread(coll.get)
            return results.get("documents", [])  # type: ignore[no-any-return]
        except Exception as e:  # noqa: BLE001
            logger.warning("get_all_facts failed: %s", e)
            return []
    def get_all_facts_sync(self) -> list[str]:
        return _run_async(self.get_all_facts())  # type: ignore[no-any-return]
    async def store_emotion_log(self, emotion: str, intensity: float, trigger: str = "") -> str | None:
        coll = self._collections.get("emotion_logs")
        if coll is None:
            return None
        doc = f"情感: {emotion}, 强度: {intensity:.2f}, 触发: {trigger}"
        meta = {
            "timestamp": datetime.now(tz=timezone.utc).isoformat(),
            "emotion": emotion,
            "intensity": intensity,
            "trigger": trigger,
        }
        try:
            doc_id = f"emotion_{datetime.now(tz=timezone.utc).strftime('%Y%m%d%H%M%S%f')}"
            await asyncio.to_thread(coll.add, documents=[doc], metadatas=[meta], ids=[doc_id])
            return doc_id
        except Exception as e:  # noqa: BLE001
            logger.warning("store_emotion_log failed: %s", e)
            return None
    def store_emotion_log_sync(self, emotion: str, intensity: float, trigger: str = "") -> str | None:
        return _run_async(self.store_emotion_log(emotion, intensity, trigger))  # type: ignore[no-any-return]
    async def get_recent_emotions(self, n: int = 10) -> list[dict[str, Any]]:
        coll = self._collections.get("emotion_logs")
        if coll is None:
            return []
        try:
            results = await asyncio.to_thread(coll.get, limit=n)
            if not results or not results.get("metadatas"):
                return []
            items = []
            for meta, doc in zip(results["metadatas"], results["documents"], strict=False):
                items.append({"metadata": meta, "content": doc})
            return items
        except Exception as e:  # noqa: BLE001
            logger.warning("get_recent_emotions failed: %s", e)
            return []
    def get_recent_emotions_sync(self, n: int = 10) -> list[dict[str, Any]]:
        return _run_async(self.get_recent_emotions(n))  # type: ignore[no-any-return]
    async def _search(
        self, collection_name: str, query: str, top_k: int,
        where: dict | None = None,
        *, scope: str = "scoped",
    ) -> list[dict[str, Any]]:
        coll = self._collections.get(collection_name)
        if coll is None:
            return []
        if scope == "global":
            logger.warning(
                "vector global search (explicit): collection=%s top_k=%s",
                collection_name, top_k,
            )
        elif _scope_guard_enabled() and not _where_has_owner_key(where):
            raise VectorScopeError(
                f"scoped 向量检索缺归属键: collection={collection_name}, "
                f"原因={'where 为空' if not where else 'where 未命中 user_key/session_id'}；"
                f"合法全局检索请显式传 scope='global'（回滚开关 VECTOR_SCOPE_GUARD=0）"
            )
        try:
            kwargs: dict[str, Any] = {"query_texts": [query], "n_results": top_k}
            if where:
                kwargs["where"] = {"$and": [{k: v} for k, v in where.items()]} if len(where) > 1 else where
            results = await asyncio.to_thread(coll.query, **kwargs)
            if not results or not results.get("documents"):
                return []
            items = []
            for i, doc in enumerate(results["documents"][0]):
                meta = results["metadatas"][0][i] if results.get("metadatas") else {}
                items.append({
                    "content": doc,
                    "metadata": meta,
                    "distance": results["distances"][0][i] if results.get("distances") else 0,
                })
            return items
        except Exception as e:  # noqa: BLE001
            logger.warning("Search failed on %s: %s", collection_name, e)
            return []
    _SEARCH_ROUTES = {
        "episode": ("episodic_memory", {"type": "episode"}),
        "fact": ("user_facts", None),
        "reflection": ("episodic_memory", {"type": "reflection"}),
    }
    async def search(self, query: str, top_k: int = 5, filter_dict: dict | None = None) -> list[dict[str, Any]]:
        if top_k <= 0:
            return []
        filters = dict(filter_dict or {})
        route = self._SEARCH_ROUTES.get(filters.get("type", ""))
        if route:
            filters.pop("type", None)
            filters.update(route[1] or {})
            return await self._search(route[0], query, top_k, where=filters or None)
        all_results: list[dict[str, Any]] = []
        for name in self._collections:
            all_results.extend(await self._search(name, query, top_k, where=filters or None))
        return sorted(all_results, key=lambda row: row.get("distance", 0))[:top_k]
    def search_sync(self, query: str, top_k: int = 5, filter_dict: dict | None = None) -> list[dict[str, Any]]:
        return _run_async(self.search(query, top_k, filter_dict))  # type: ignore[no-any-return]
    async def store_text(self, text: str, metadata: dict | None = None,
                   collection: str = "episodic_memory") -> str | None:
        coll = self._collections.get(collection)
        if coll is None:
            return None
        doc_id = self.document_id("text", text, metadata)
        try:
            await asyncio.to_thread(coll.upsert, documents=[text], metadatas=[metadata or {}], ids=[doc_id])
            return doc_id
        except Exception as e:  # noqa: BLE001
            logger.warning("store_text failed: %s", e)
            return None
    def store_text_sync(self, text: str, metadata: dict | None = None,
                   collection: str = "episodic_memory") -> str | None:
        return _run_async(self.store_text(text, metadata, collection))  # type: ignore[no-any-return]
    def invalidate_fact_derivatives(self, fact: str, user_key: str) -> None:
        facts = self._collections.get("user_facts")
        if facts is not None:
            facts.delete(ids=[self.document_id("fact", fact, {"user_key": user_key})])
        semantic = self._collections.get("semantic_knowledge")
        if semantic is not None:
            semantic.delete(where={"user_key": user_key})
        episodic = self._collections.get("episodic_memory")
        if episodic is not None:
            episodic.delete(where={"$and": [{"type": "reflection"}, {"session_id": user_key}]})
    def purge_owner_data(
        self, user_keys: list[str], session_ids: list[str],
        character_ids: list[str] | None = None,
    ) -> dict[str, int]:
        conds: list[dict[str, Any]] = []
        if user_keys:
            conds.append({"user_key": {"$in": list(user_keys)}})
        if session_ids:
            conds.append({"session_id": {"$in": list(session_ids)}})
        if character_ids:
            conds.append({"character_id": {"$in": list(character_ids)}})
        if not conds:
            return {}
        where = conds[0] if len(conds) == 1 else {"$or": conds}
        receipt: dict[str, int] = {}
        for name in self.COLLECTIONS:
            coll = self._collections.get(name)
            if coll is None:
                continue
            try:
                before = coll.count()
                coll.delete(where=where)
                receipt[name] = max(0, int(before) - int(coll.count()))
            except Exception as e:
                raise RuntimeError(f"向量集合 {name} 清除失败: {e}") from e
        return receipt
    def count_owner_data(
        self, user_keys: list[str], session_ids: list[str],
        character_ids: list[str] | None = None,
    ) -> dict[str, int]:
        conds: list[dict[str, Any]] = []
        if user_keys:
            conds.append({"user_key": {"$in": list(user_keys)}})
        if session_ids:
            conds.append({"session_id": {"$in": list(session_ids)}})
        if character_ids:
            conds.append({"character_id": {"$in": list(character_ids)}})
        if not conds:
            return {}
        where = conds[0] if len(conds) == 1 else {"$or": conds}
        counts: dict[str, int] = {}
        for name in self.COLLECTIONS:
            coll = self._collections.get(name)
            if coll is None:
                continue
            try:
                got = coll.get(where=where, include=[])
                counts[name] = len(got.get("ids") or [])
            except Exception as e:  # noqa: BLE001
                raise RuntimeError(f"向量集合 {name} 残留查询失败: {e}") from e
        return counts
    def health_check(self) -> dict:
        return {
            "chromadb_available": HAS_CHROMADB,
            "collections": {
                name: coll is not None for name, coll in self._collections.items()
            },
            "path": self.chroma_path,
        }
