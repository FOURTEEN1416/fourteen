"""1.9.1 向量事实角色元数据 + 存量回填契约测试。

覆盖：
- 写入向量事实时携带 character_id 元数据；
- 检索按当前角色过滤：别的角色向量不可见；空/缺失元数据兼容可见；
- 存量回填按 user_facts 的 character_id 校正向量元数据，空角色保留空值；
- 迁移幂等：重复执行不重复更新。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shisi.memory.legacy.semantic_memory import SemanticMemory  # noqa: E402
from shisi.memory.legacy.structured_memory import StructuredMemory  # noqa: E402
from shisi.memory.legacy.vector_memory import VectorMemory  # noqa: E402
from shisi.memory.legacy.vector_role_migration import run_backfill  # noqa: E402


class _FakeColl:
    def __init__(self) -> None:
        self.docs: dict[str, dict[str, Any]] = {}

    def add(self, documents: list[str], metadatas: list[dict], ids: list[str]) -> None:
        for doc, meta, doc_id in zip(documents, metadatas, ids, strict=False):
            self.docs[doc_id] = {"document": doc, "metadata": dict(meta)}

    def upsert(self, ids: list[str], metadatas: list[dict], documents: list[str]) -> None:
        for doc_id, meta, doc in zip(ids, metadatas, documents, strict=False):
            self.docs[doc_id] = {"document": doc, "metadata": dict(meta)}

    def get(self, include: list[str] | None = None, ids: list[str] | None = None) -> dict[str, list]:
        kept = [i for i in ids if i in self.docs] if ids else list(self.docs)
        rows = [self.docs[i] for i in kept]
        return {
            "ids": kept,
            "documents": [row["document"] for row in rows],
            "metadatas": [row["metadata"] for row in rows],
        }


class _FakeVM:
    """最小向量后端：内存集合 + 朴素检索，绕开 chromadb 依赖。"""

    def __init__(self) -> None:
        self._collections = {"user_facts": _FakeColl(), "semantic_knowledge": _FakeColl()}

    def store_fact(self, fact: str, category: str = "general", confidence: float = 0.5,
                   user_key: str = "", character_id: str = "") -> str:
        coll = self._collections["user_facts"]
        doc_id = VectorMemory.document_id(
            "fact", fact, {"user_key": user_key, "character_id": character_id}
        )
        coll.add(
            [fact],
            [{"category": category, "confidence": confidence,
              "user_key": user_key, "character_id": character_id}],
            [doc_id],
        )
        return doc_id

    def _search(self, coll_name: str, query: str, top_k: int,
                where: dict[str, Any] | None = None, scope: str | None = None) -> list[dict]:
        coll = self._collections[coll_name]
        out: list[dict] = []
        for doc_id, row in coll.docs.items():
            meta = row["metadata"]
            if where and "user_key" in where and meta.get("user_key") != where["user_key"]:
                continue
            out.append({"id": doc_id, "content": row["document"], "metadata": meta})
        return out[:top_k]


class _FakeSM:
    """结构化后端替身：事实存在性检查一律通过。"""

    def identity_keys(self, user_key: str) -> list[str]:
        return [str(user_key or "")]

    def has_active_fact(self, fact: str, user_key: str, character_id: str = "") -> bool:
        return True

    def search_facts(self, query: str, user_key: str | None = None,
                     character_id: str = "") -> list[dict]:
        return []

    def add_fact_receipt(self, fact: str, category: str = "general", confidence: float = 0.5,
                         source: str = "", user_key: str = "", topics: Any = None,
                         source_last_id: Any = None, character_id: str = "") -> dict[str, Any]:
        return {"fact_id": 1, "action": "inserted", "user_key": user_key,
                "character_id": character_id}


def test_write_fact_carries_character_id() -> None:
    """写入向量事实：元数据带 character_id。"""
    vm = _FakeVM()
    sem = SemanticMemory(vm, _FakeSM())

    sem.write_fact("喜欢爬山", category="hobby", confidence=0.8,
                   user_key="u1", character_id="c1")

    coll = vm._collections["user_facts"]
    assert len(coll.docs) == 1
    row = next(iter(coll.docs.values()))
    assert row["metadata"]["character_id"] == "c1"
    assert row["metadata"]["user_key"] == "u1"


def test_search_isolates_by_character_empty_meta_compatible() -> None:
    """检索隔离：别的角色向量不可见；空/缺失角色元数据兼容可见。"""
    vm = _FakeVM()
    facts = [
        ("爱打篮球", {"user_key": "u1", "character_id": "c1"}),
        ("爱吃辣", {"user_key": "u1", "character_id": "c2"}),
        ("养猫", {"user_key": "u1"}),  # 早期存量：无角色元数据
    ]
    for fact, meta in facts:
        doc_id = VectorMemory.document_id("fact", fact, meta)
        vm._collections["user_facts"].add([fact], [meta], [doc_id])

    sem = SemanticMemory(vm, _FakeSM())
    results = sem.search("爱好", user_key="u1", character_id="c1")
    contents = {r["content"] for r in results["vector"]}

    assert "爱打篮球" in contents
    assert "养猫" in contents  # 空角色兼容可见
    assert "爱吃辣" not in contents  # 别的角色不可串


def test_backfill_migrates_character_id_idempotent(tmp_path: Path) -> None:
    """存量回填：按 user_facts 角色校正向量元数据；空角色保留空值；重复跑幂等。"""
    sm = StructuredMemory(str(tmp_path / "facts.db"))
    sm.add_fact("周末去徒步", category="hobby", confidence=0.8,
                user_key="u1", character_id="c1")
    sm.add_fact("不爱吃香菜", category="hobby", confidence=0.7,
                user_key="u1", character_id="")
    sm.add_fact("在准备考试", category="study", confidence=0.9,
                user_key="u2", character_id="c2")

    vm = _FakeVM()
    # 早期存量向量：元数据不带 character_id（f3 无对应向量，模拟缺失）
    legacy = [("周末去徒步", "u1"), ("不爱吃香菜", "u1")]
    for fact, user_key in legacy:
        doc_id = VectorMemory.document_id("fact", fact, {"user_key": user_key})
        vm._collections["user_facts"].add([fact], [{"user_key": user_key}], [doc_id])

    first = run_backfill(structured_memory=sm, vector_memory=vm)
    assert first["scanned"] == 3
    assert first["matched"] == 1
    assert first["updated"] == 1
    assert first["unresolved"] == 1

    coll = vm._collections["user_facts"]
    metas = [row["metadata"] for row in coll.docs.values()]
    filled = [m for m in metas if m.get("character_id") == "c1"]
    assert len(filled) == 1
    empty_meta = [m for m in metas if not m.get("character_id")]
    assert len(empty_meta) == 1  # 空角色保留空值兼容

    # 幂等：第二次跑不再产生更新
    second = run_backfill(structured_memory=sm, vector_memory=vm)
    assert second["updated"] == 0
    assert second["matched"] == 1
