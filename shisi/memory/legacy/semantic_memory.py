from __future__ import annotations

import hashlib
import inspect
import logging
import re

logger = logging.getLogger("semantic_memory")
class SemanticMemory:
    def __init__(self, vector_memory, structured_memory):
        self._vm = vector_memory
        self._sm = structured_memory
        self._fact_cache: set[str] = set()
    @staticmethod
    def _hash(fact: str, user_key: str = "") -> str:
        return hashlib.md5(f"{user_key}:{fact}".encode()).hexdigest()
    @staticmethod
    def _accepts_user_key(fn) -> bool:
        import inspect
        try:
            return "user_key" in inspect.signature(fn).parameters
        except (TypeError, ValueError):
            return False
    def add_fact(self, fact: str, category: str = "general",
                 confidence: float = 0.5, source: str = "",
                 importance: float = 0.5, user_key: str = "",
                 topics: str | list[str] | None = None,
                 **kwargs) -> bool:
        receipt = self.write_fact(
            fact, category=category, confidence=confidence, source=source,
            importance=importance, user_key=user_key, topics=topics, **kwargs,
        )
        return receipt.get("action") in (
            "inserted", "reinforced", "skipped_deleted_source",
        )
    def write_fact(self, fact: str, category: str = "general",
                   confidence: float = 0.5, source: str = "",
                   importance: float = 0.5, user_key: str = "",
                   topics: str | list[str] | None = None,
                   **kwargs) -> dict:
        receipt: dict = {
            "fact_id": -1, "action": "invalid", "user_key": user_key or "",
            "source_last_id": kwargs.get("source_last_id"), "vector_stored": False,
        }
        try:
            receipt.update(self._structured_write_receipt(fact, category, confidence, source, user_key, topics, kwargs))
            if int(receipt.get("fact_id") or -1) > 0:
                self._fact_cache.add(self._hash(fact, user_key))
                receipt["vector_stored"] = self._derive_fact_vector(
                    fact, category, confidence, importance, user_key,
                )
            return receipt
        except Exception as e:  # noqa: BLE001
            logger.error("Failed to add fact: %s", e)
            receipt["action"] = "failed"
            return receipt
    def _structured_write_receipt(self, fact, category, confidence, source,
                                  user_key, topics, kwargs) -> dict:
        producer = getattr(self._sm, "add_fact_receipt", None)
        if callable(producer):
            return dict(producer(
                fact, category=category, confidence=confidence, source=source,
                user_key=user_key, topics=topics,
                source_last_id=kwargs.get("source_last_id"),
            ))
        if self._accepts_user_key(self._sm.add_fact):
            try:
                fact_id = self._sm.add_fact(
                    fact, category, confidence, source,
                    user_key=user_key, topics=topics,
                    source_last_id=kwargs.get("source_last_id"),
                )
            except TypeError:
                fact_id = self._sm.add_fact(fact, category, confidence, source, user_key=user_key)
        else:
            fact_id = self._sm.add_fact(fact, category, confidence, source)
        fact_id = int(fact_id or -1)
        action = ("invalid" if fact_id == -1
                  else "skipped_deleted_source" if fact_id == -2
                  else "inserted")
        return {"fact_id": fact_id, "action": action}
    def _derive_fact_vector(self, fact, category, confidence, importance, user_key) -> bool:
        stored = False
        try:
            store = getattr(self._vm, "store_fact", None)
            if callable(store):
                import inspect
                if inspect.iscoroutinefunction(store):
                    from utils.async_utils import run_async
                    if self._accepts_user_key(store):
                        run_async(store(fact, category, confidence,
                                        user_key=user_key))
                    else:
                        run_async(store(fact, category, confidence))
                    stored = True
                else:
                    try:
                        store(fact, category, confidence, user_key=user_key)
                    except TypeError:
                        store(fact, category, confidence)
                    stored = True
            if not stored and callable(getattr(self._vm, "store_text_sync", None)):
                self._vm.store_text_sync(fact, {
                    "type": "fact", "category": category,
                    "confidence": confidence, "user_key": user_key or "",
                })
                stored = True
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to store fact vector: %s", e)
        try:
            coll = getattr(self._vm, "_collections", None)
            coll = coll() if callable(coll) else coll
            c = coll.get("semantic_knowledge") if isinstance(coll, dict) else None
            if c is not None and hasattr(c, "add"):
                doc_id = f"sk_{self._hash(fact, user_key)}"
                c.add(
                    documents=[fact],
                    metadatas=[{
                        "category": category,
                        "confidence": confidence,
                        "importance": importance,
                        "user_key": user_key or "",
                    }],
                    ids=[doc_id],
                )
        except Exception as e:  # noqa: BLE001
            logger.debug("semantic_knowledge store failed: %s", e)
        return stored
    @staticmethod
    def _meta_user_key(row: dict) -> str:
        meta = row.get("metadata") or {}
        return str(meta.get("user_key") or row.get("user_key") or "")
    def search(self, query: str, top_k: int = 5,
               user_key: str | None = None) -> dict[str, list]:
        results: dict[str, list] = {"vector": [], "structured": [], "exact": []}
        try:
            raw_vec: list = []
            from utils.async_utils import run_async
            _group = (
                self._sm.identity_keys(str(user_key))
                if user_key is not None and hasattr(self._sm, "identity_keys")
                else None
            )
            _where: dict | None = None
            if user_key is None:
                _where = None
            elif _group and len(_group) > 1:
                _where = {"$or": [{"user_key": str(k)} for k in _group]}
            else:
                _where = {"user_key": str(user_key)}
            if hasattr(self._vm, "_search"):
                try:
                    if user_key is None:
                        _ret = self._vm._search(
                            "user_facts", query, top_k, where=_where, scope="global",
                        )
                    else:
                        _ret = self._vm._search("user_facts", query, top_k, where=_where)
                except TypeError:
                    _ret = self._vm._search("user_facts", query, top_k)
                raw_vec = (run_async(_ret) or []) if inspect.isawaitable(_ret) else (_ret or [])
            elif hasattr(self._vm, "search_sync"):
                raw_vec = self._vm.search_sync(
                    query, top_k=top_k, filter_dict={"type": "fact"}
                ) or []
            raw_vec = raw_vec if isinstance(raw_vec, list) else []
            if user_key is not None:
                allowed_vec = set(
                    _group if _group else [str(user_key)]
                )
                raw_vec = [
                    r for r in raw_vec
                    if self._meta_user_key(r) in allowed_vec
                ]
            checker = getattr(self._sm, "has_active_fact", None)
            if checker is not None and user_key is not None:
                raw_vec = [r for r in raw_vec if checker(str(r.get("content") or ""), str(user_key))]
            results["vector"] = raw_vec[:top_k]
        except Exception as e:  # noqa: BLE001
            logger.warning("Vector fact search failed: %s", e)
        try:
            if user_key is not None:
                if self._accepts_user_key(self._sm.search_facts):
                    structured = self._sm.search_facts(query, user_key=user_key) or []
                else:
                    structured = []
            else:
                structured = self._sm.search_facts(query) or []
            results["structured"] = structured
            results["exact"] = structured
        except Exception as e:  # noqa: BLE001
            logger.warning("Fact search failed: %s", e)
        return results
    def extract_facts_from_message(self, message: str) -> list[dict]:
        facts = []
        patterns = [
            (r"我喜欢(.+)", "preference"),
            (r"我讨厌(.+)", "dislike"),
            (r"我是(.+)", "identity"),
            (r"我在(.+)(工作|上学)", "occupation"),
            (r"我的(.+)是(.+)", "attribute"),
        ]
        for pattern, category in patterns:
            matches = re.findall(pattern, message)
            for match in matches:
                fact_text = match if isinstance(match, str) else match[-1]
                facts.append({
                    "fact": fact_text.strip(),
                    "category": category,
                    "confidence": 0.6,
                })
        return facts
    def get_facts(self, category: str | None = None,
                  min_confidence: float = 0.0, limit: int = 50,
                  user_key: str | None = None, **kwargs) -> list[dict]:
        try:
            if user_key is not None and self._accepts_user_key(self._sm.get_facts):
                raw = self._sm.get_facts(
                    category, min_confidence, limit, user_key=user_key
                ) or []
            elif category is not None:
                raw = self._sm.get_facts(category, min_confidence=min_confidence, limit=limit) or []
            else:
                raw = self._sm.get_facts(category, limit=limit) or []
            out = []
            for r in raw:
                out.append({
                    "id": r.get("id", 0),
                    "fact": r.get("fact", r.get("content", "")),
                    "category": r.get("category", category or "general"),
                    "confidence": r.get("confidence", 0.5),
                    "source": r.get("source", ""),
                    "user_key": r.get("user_key", ""),
                    "access_count": r.get("access_count", 0),
                    "created_at": str(r.get("created_at", "")),
                })
            return out
        except Exception as e:  # noqa: BLE001
            logger.warning("get_facts failed: %s", e)
            return []
    def update_confidence(self, fact_id: int, confidence: float):
        self._sm.update_fact_confidence(fact_id, confidence)
    def delete_fact(self, fact_id: int, user_key: str = "", **kwargs):
        if self._accepts_user_key(self._sm.delete_fact):
            self._sm.delete_fact(fact_id, user_key=user_key)
        else:
            self._sm.delete_fact(fact_id)
