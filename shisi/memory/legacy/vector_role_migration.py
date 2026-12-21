"""存量向量事实角色元数据回填（幂等，可重复执行）。

背景：早期 ``user_facts`` 向量只写 ``user_key``，没有 ``character_id`` 元数据，角色隔离
由结构化表兜底。本迁移按结构化 ``user_facts`` 的 ``character_id`` 回填到向量元数据；
结构化侧角色为空的事实保留空值——空角色事实在检索侧兼容可见，不会串到其他角色。

幂等口径：重复执行只校正元数据，不新增/删除向量；已是目标角色的条目直接跳过。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("shisi.memory.legacy.vector_role_migration")

RECEIPT_KEYS = ("scanned", "matched", "updated", "unresolved", "vector_missing")


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).strip()


def run_backfill(
    *,
    structured_memory: Any = None,
    vector_memory: Any = None,
    sqlite_db_path: str | None = None,
    chroma_path: str | None = None,
) -> dict[str, int]:
    """回填 ``user_facts`` 向量的 ``character_id`` 元数据。

    可注入现成的 sm/vm（测试 / 管线启动）；缺省时按默认路径新建。

    返回 ``{scanned, matched, updated, unresolved, vector_missing}``：
      - ``scanned``：结构化活跃事实条数；
      - ``matched``：在向量库按 (user_key, 文本) 命中的条数；
      - ``updated``：元数据被回填 / 校正的条数；
      - ``unresolved``：结构化侧角色为空、保留空值兼容的条数；
      - ``vector_missing``：向量集合不可用（跳过）标记。
    """
    receipt: dict[str, int] = {k: 0 for k in RECEIPT_KEYS}
    sm = structured_memory
    vm = vector_memory
    close_sm = False
    try:
        if sm is None:
            from shisi.memory.legacy.structured_memory import StructuredMemory

            sm = StructuredMemory(sqlite_db_path) if sqlite_db_path else StructuredMemory()
            close_sm = True
        if vm is None:
            from shisi.memory.legacy.vector_memory import VectorMemory

            vm = VectorMemory(chroma_path) if chroma_path else VectorMemory()

        collections = getattr(vm, "_collections", None)
        coll = collections.get("user_facts") if isinstance(collections, dict) else None
        if coll is None:
            receipt["vector_missing"] = 1
            logger.warning("向量集合 user_facts 不可用，跳过角色元数据回填")
            return receipt

        facts = sm.get_facts(min_confidence=0.0, limit=-1)
        receipt["scanned"] = len(facts)

        # 向量侧索引：(user_key, 归一化文本) -> doc_id（兼容早期不带角色的 doc_id 哈希）
        vector_index: dict[tuple[str, str], str] = {}
        try:
            dumped = coll.get(include=["documents", "metadatas", "ids"])
            docs = dumped.get("documents") or []
            metas = dumped.get("metadatas") or []
            ids = dumped.get("ids") or []
            for doc, meta, doc_id in zip(docs, metas, ids, strict=False):
                meta = meta or {}
                key = (str(meta.get("user_key") or ""), _norm(str(doc or "")))
                if doc_id and key[1]:
                    vector_index[key] = str(doc_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取向量集合失败，跳过回填: %s", exc)
            receipt["vector_missing"] = 1
            return receipt

        for row in facts:
            fact_text = _norm(str(row.get("fact") or ""))
            if not fact_text:
                continue
            user_key = str(row.get("user_key") or "")
            cid = str(row.get("character_id") or "").strip()
            if not cid:
                receipt["unresolved"] += 1
                continue
            doc_id = vector_index.get((user_key, fact_text))
            if not doc_id:
                continue
            receipt["matched"] += 1

            existing: dict[str, Any] = {}
            doc_text = fact_text
            try:
                one = coll.get(ids=[doc_id], include=["metadatas", "documents"])
                metas = one.get("metadatas") or []
                docs = one.get("documents") or []
                if metas:
                    existing = dict(metas[0] or {})
                if docs:
                    doc_text = str(docs[0] or fact_text)
            except Exception as exc:  # noqa: BLE001
                logger.debug("读取既有向量元数据失败 doc=%s: %s", doc_id, exc)

            if str(existing.get("character_id") or "") == cid:
                continue  # 已是目标角色，幂等跳过
            existing["character_id"] = cid
            existing.setdefault("user_key", user_key)
            try:
                coll.upsert(ids=[doc_id], metadatas=[existing], documents=[doc_text])
                receipt["updated"] += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("回填向量角色元数据失败 doc=%s: %s", doc_id, exc)

        logger.info("向量事实角色回填完成: %s", receipt)
        return receipt
    finally:
        if close_sm:
            with __import__("contextlib").suppress(Exception):
                sm.close()
