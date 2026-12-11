from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("tone_mimic")
@contextlib.contextmanager
def _silence_stdout():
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
try:
    import chromadb
    from chromadb.api.models.Collection import Collection
    from chromadb.utils import embedding_functions
    HAS_CHROMADB = True
except ImportError:
    HAS_CHROMADB = False
    Collection = Any  # type: ignore
@dataclass
class StyleProfile:
    formality: float = 0.3
    emotion_expr: float = 0.8
    emoji_freq: float = 0.6
    sentence_len: str = "short"
    pet_name: str = ""
    self_name: str = ""
    catch_phrases: list[str] = field(default_factory=list)
    topics_like: list[str] = field(default_factory=list)
    topics_dislike: list[str] = field(default_factory=list)
    punctuation_style: str = "normal"
    first_person: str = "我"
class ToneMimic:
    def __init__(
        self,
        chroma_path: str = "./data/chroma_db",
        collection_name: str = "chat_style",
    ):
        self.chroma_path = os.path.abspath(chroma_path)
        self.collection_name = collection_name
        self._collection: Collection | None = None
        self._client: Any = None
        self.style_profile = StyleProfile()
        if HAS_CHROMADB:
            self._init_chromadb()
        else:
            logger.warning("chromadb not installed, ToneMimic runs in fallback mode")
    def _init_chromadb(self) -> None:
        try:
            os.makedirs(self.chroma_path, exist_ok=True)
            self._client = chromadb.PersistentClient(path=self.chroma_path)
            with _silence_stdout():
                ef = embedding_functions.DefaultEmbeddingFunction()
            self._collection = self._client.get_or_create_collection(
                name=self.collection_name,
                embedding_function=ef,
            )
        except BaseException as e:  # noqa: BLE001
            logger.warning("ChromaDB init failed, ToneMimic running in fallback mode: %s", e)
            self._client = None
            self._collection = None
            return
        logger.info("ChromaDB initialized at %s", self.chroma_path)
    def add_conversation(self, user_msg: str, reply: str, metadata: dict | None = None) -> None:
        if self._collection is None:
            return
        doc = f"User: {user_msg}\nYou: {reply}"
        meta = {
            "timestamp": datetime.now(tz=timezone.utc).isoformat(),
            "type": "chat",
            "user_msg_len": len(user_msg),
            "reply_len": len(reply),
        }
        if metadata:
            meta.update(metadata)
        doc_id = f"chat_{hashlib.md5(doc.encode()).hexdigest()[:12]}"
        try:
            self._collection.add(
                documents=[doc],
                metadatas=[meta],  # type: ignore[list-item]
                ids=[doc_id],
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to add conversation: %s", e)
    def retrieve_style_examples(self, query: str, top_k: int = 3) -> list[str]:
        if self._collection is None:
            return []
        try:
            results = self._collection.query(
                query_texts=[query],
                n_results=top_k,
            )
            if results and results.get("documents"):
                return results["documents"][0]  # type: ignore[index]
        except Exception as e:  # noqa: BLE001
            logger.warning("Style retrieval failed: %s", e)
        return []
    def get_style_prompt(self) -> str:
        p = self.style_profile
        parts = ["[说话风格参考]"]
        if p.formality < 0.3:
            parts.append("- 语气：非常随意自然，像日常聊天")
        elif p.formality < 0.6:
            parts.append("- 语气：适度放松，偶尔带点俏皮")
        else:
            parts.append("- 语气：偏向正式，但有温度")
        if p.emotion_expr > 0.6:
            parts.append("- 情感：丰富外露，不掩饰情绪")
        elif p.emotion_expr > 0.3:
            parts.append("- 情感：适度表达，看场合")
        else:
            parts.append("- 情感：内敛含蓄")
        if p.emoji_freq > 0.7:
            parts.append("- 表情：经常使用~和ww，表达语气")
        elif p.emoji_freq > 0.3:
            parts.append("- 表情：偶尔带个～或w")
        if p.pet_name:
            parts.append(f"- 称呼对方：{p.pet_name}")
        if p.self_name:
            parts.append(f"- 自称：{p.self_name}")
        if p.catch_phrases:
            phrases = "、".join(p.catch_phrases[:3])
            parts.append(f"- 口头禅：{phrases}")
        if p.sentence_len == "short":
            parts.append("- 句子：偏短，干脆利落")
        elif p.sentence_len == "long":
            parts.append("- 句子：偏长，娓娓道来")
        return "\n".join(parts)
    def analyze_style(self, chat_history: list[dict[str, str]]) -> StyleProfile:
        if not chat_history:
            return self.style_profile
        replies = [m["content"] for m in chat_history if m.get("role") == "assistant"]
        if not replies:
            return self.style_profile
        total_replies = len(replies)
        total_chars = sum(len(r) for r in replies)
        emoji_count = sum(1 for r in replies for c in r if c in "～~❤️😊😝🥰✨😘😳🤔💕🥺😏😭😤💪😌")
        exclaim_count = sum(1 for r in replies if r.endswith("！") or r.endswith("!"))
        question_count = sum(1 for r in replies if r.endswith("？") or r.endswith("?"))
        avg_len = total_chars / total_replies if total_replies else 0
        if avg_len < 20:
            self.style_profile.sentence_len = "short"
        elif avg_len < 50:
            self.style_profile.sentence_len = "medium"
        else:
            self.style_profile.sentence_len = "long"
        self.style_profile.emoji_freq = min(1.0, emoji_count / max(1, total_replies) / 3)
        if exclaim_count > total_replies * 0.5:
            self.style_profile.punctuation_style = "exclamation"
        elif question_count > total_replies * 0.3:
            self.style_profile.punctuation_style = "question"
        all_text = " ".join(replies)
        words = re.findall(r'[\u4e00-\u9fff]{2,4}', all_text)
        if words:
            word_freq = Counter(words)
            common = [w for w, c in word_freq.most_common(5) if c >= 2]
            self.style_profile.catch_phrases = common[:3]
        logger.info("Style analysis complete: %d replies, avg_len=%.1f", total_replies, avg_len)
        return self.style_profile
    def update_style_profile(self, updates: dict) -> None:
        for key, value in updates.items():
            if hasattr(self.style_profile, key):
                setattr(self.style_profile, key, value)
    def to_dict(self) -> dict:
        return asdict(self.style_profile)
    def from_dict(self, data: dict) -> None:
        for key, value in data.items():
            if hasattr(self.style_profile, key):
                setattr(self.style_profile, key, value)
    def health_check(self) -> dict:
        return {
            "chromadb_available": HAS_CHROMADB,
            "chromadb_connected": self._collection is not None,
            "collection": self.collection_name,
            "style_profile": self.to_dict(),
        }
