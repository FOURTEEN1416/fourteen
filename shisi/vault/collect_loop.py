from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from shisi.character.character_card_v2 import CharaCardV2Parser
from shisi.character.models import CharaCardV2
from shisi.knowledge.character_knowledge_service import (
    CharacterKnowledgeService,
    get_knowledge_service,
)
from shisi.knowledge.retriever import KnowledgeChunk
from shisi.knowledge.source_store import chunk_fingerprint

from ._persona_adapter import PersonaAdapter

logger = logging.getLogger("shisi.vault.collect_loop")
class VaultCollector:
    def __init__(
        self,
        knowledge_service: CharacterKnowledgeService | None = None,
    ):
        self._service = knowledge_service or get_knowledge_service()
    def collect_card(self, character_id: str, card: CharaCardV2) -> int:
        features = PersonaAdapter.extract(card)
        chunks = self._features_to_chunks(character_id, features, card)
        if not chunks:
            logger.warning("知识宝库收集无内容: %s", character_id)
            return 0
        count, changed = self._service.upsert_source(
            character_id,
            key="vault",
            kind="vault",
            version=chunk_fingerprint(chunks),
            chunks=chunks,
        )
        logger.info(
            "知识宝库收集完成: %s → %d 知识块（特征, changed=%s）",
            character_id, count, changed,
        )
        return count
    def collect_batch(
        self, cards: dict[str, CharaCardV2]
    ) -> dict[str, int]:
        results: dict[str, int] = {}
        for cid, card in cards.items():
            results[cid] = self.collect_card(cid, card)
        return results
    def collect_from_json(
        self, character_id: str, json_path: str | Path
    ) -> int:
        with open(json_path, encoding="utf-8") as f:
            import json
            data = json.load(f)
        card = CharaCardV2Parser.parse(data)
        return self.collect_card(character_id, card)
    def _features_to_chunks(
        self, character_id: str, features: Any, card: CharaCardV2
    ) -> list[KnowledgeChunk]:
        chunks: list[KnowledgeChunk] = []
        for i, anchor in enumerate(features.core_anchors):
            chunks.append(KnowledgeChunk(
                content=anchor,
                source="vault.core_anchor",
                source_id=f"{character_id}_anchor_{i}",
            ))
        for i, style in enumerate(features.speaking_style):
            chunks.append(KnowledgeChunk(
                content=style,
                source="vault.speaking_style",
                source_id=f"{character_id}_style_{i}",
            ))
        for i, bg in enumerate(features.background):
            if bg.strip():
                chunks.append(KnowledgeChunk(
                    content=bg,
                    source="vault.background",
                    source_id=f"{character_id}_bg_{i}",
                ))
        for i, rel in enumerate(features.relationship):
            chunks.append(KnowledgeChunk(
                content=rel,
                source="vault.relationship",
                source_id=f"{character_id}_rel_{i}",
            ))
        for i, rule in enumerate(features.behavior_rules):
            chunks.append(KnowledgeChunk(
                content=rule,
                source="vault.behavior_rule",
                source_id=f"{character_id}_rule_{i}",
            ))
        return chunks
