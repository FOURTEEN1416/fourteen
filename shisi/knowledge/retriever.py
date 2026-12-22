from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from shisi.knowledge import rust_scorer


@dataclass
class KnowledgeChunk:
    content: str
    source: str = ""
    source_id: str = ""
    score: float = 0.0
@dataclass
class RetrievalResult:
    chunks: list[KnowledgeChunk] = field(default_factory=list)
    total_chunks: int = 0
    ranked: bool = False
    def get_top(self, k: int = 3) -> list[KnowledgeChunk]:
        if self.ranked:
            return self.chunks[:k]
        return sorted(self.chunks, key=lambda c: c.score, reverse=True)[:k]
    def to_prompt_context(self, k: int = 3) -> str:
        top = self.get_top(k)
        if not top:
            return ""
        sections = []
        for i, chunk in enumerate(top, 1):
            header = f"【知识 {i}】"
            if chunk.source:
                header += f"（来自: {chunk.source}）"
            sections.append(f"{header}\n{chunk.content}")
        return "\n\n".join(sections)
class KeywordRetriever:
    _STOP_WORDS: set[str] = {
        "的", "了", "在", "是", "我", "有", "和", "就", "不", "人",
        "都", "一", "一个", "上", "也", "很", "到", "说", "要", "去",
        "你", "会", "着", "没有", "看", "好", "自己", "这", "他", "她",
        "它", "们", "那", "什么", "怎么", "啊", "吧", "呢", "吗", "呀",
        "the", "a", "an", "is", "are", "was", "were", "be", "been",
        "i", "you", "he", "she", "it", "we", "they", "this", "that",
    }
    def __init__(self):
        self._chunks: list[KnowledgeChunk] = []
        self._chunk_token_counts: list[Counter] = []
        self._total_chunks: int = 0
    def index(self, chunks: list[KnowledgeChunk]) -> None:
        self._chunks = chunks
        self._chunk_token_counts = []
        for chunk in chunks:
            tokens = self._tokenize(chunk.content)
            self._chunk_token_counts.append(Counter(tokens))
        self._total_chunks = len(chunks)
    def add_chunks(self, chunks: list[KnowledgeChunk]) -> None:
        if not chunks:
            return
        self.index(self._chunks + chunks)
    def search(self, query: str, top_k: int = 5) -> RetrievalResult:
        if not self._chunks or not query.strip():
            return RetrievalResult(chunks=list(self._chunks), total_chunks=self._total_chunks)
        query_tokens = self._tokenize(query)
        if not query_tokens:
            return RetrievalResult(chunks=list(self._chunks), total_chunks=self._total_chunks)
        query_counter = Counter(query_tokens)
        scored: list[tuple[float, int]] = []
        for idx, chunk_tokens in enumerate(self._chunk_token_counts):
            score = self._compute_score(query_counter, chunk_tokens, self._chunks[idx].content)
            scored.append((score, idx))
        scored.sort(key=lambda x: x[0], reverse=True)
        result_chunks: list[KnowledgeChunk] = []
        for score, idx in scored[:top_k]:
            result_chunks.append(replace(self._chunks[idx], score=score))
        return RetrievalResult(chunks=result_chunks, total_chunks=self._total_chunks)
    def _compute_score(self, query_tokens: Counter, chunk_tokens: Counter, content: str) -> float:
        if not chunk_tokens:
            return 0.0
        match_score = 0.0
        for q_word, q_count in query_tokens.items():
            if q_word in chunk_tokens:
                tf = chunk_tokens[q_word] / max(chunk_tokens.total(), 1)
                idf_like = 1.0 / max(q_count, 1)
                match_score += tf * idf_like
        length_penalty = 1.0 / math.sqrt(max(len(content), 1))
        phrase_bonus = self._compute_phrase_bonus(query_tokens, content)
        return match_score * 10.0 + length_penalty * 2.0 + phrase_bonus * 5.0
    def _compute_phrase_bonus(self, query_tokens: Counter, content: str) -> float:
        query_words = list(query_tokens.keys())
        if len(query_words) < 2:
            return 0.0
        bonus = 0.0
        for i in range(len(query_words) - 1):
            phrase = query_words[i] + query_words[i + 1]
            if phrase in content:
                bonus += 1.0
        return bonus / max(len(query_words) - 1, 1)
    @classmethod
    def _tokenize(cls, text: str) -> list[str]:
        if not text:
            return []
        text = re.sub(r'[^\w\u4e00-\u9fff]', ' ', text)
        tokens: list[str] = []
        for en_token in text.split():
            en_clean = en_token.strip().lower()
            if en_clean and en_clean not in cls._STOP_WORDS and len(en_clean) > 1:
                tokens.append(en_clean)
        chinese_chars = re.findall(r'[\u4e00-\u9fff]', text)
        for i in range(len(chinese_chars) - 1):
            bigram = chinese_chars[i] + chinese_chars[i + 1]
            if bigram not in cls._STOP_WORDS:
                tokens.append(bigram)
        return tokens
class BM25Retriever(KeywordRetriever):
    def __init__(self, k1: float = 1.5, b: float = 0.75, use_rust: bool | None = None):
        super().__init__()
        self._k1 = k1
        self._b = b
        self._avg_doc_len: float = 0.0
        self._idf_cache: dict[str, float] = {}
        self.sources_version: int = 0
        # None → 跟随 env（rust_scorer.is_configured()）；显式 True/False 覆盖。
        self.use_rust = (
            use_rust if use_rust is not None else rust_scorer.is_configured()
        )
    def save(self, path: str | Path, sources_version: int = 0) -> None:
        data = {
            "k1": self._k1,
            "b": self._b,
            "avg_doc_len": self._avg_doc_len,
            "idf_cache": self._idf_cache,
            "sources_version": int(sources_version),
            "chunks": [
                {"content": c.content, "source": c.source, "source_id": c.source_id, "score": c.score}
                for c in self._chunks
            ],
            "token_counts": [dict(ct) for ct in self._chunk_token_counts],
            "total_chunks": self._total_chunks,
        }
        import os
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
    @classmethod
    def from_file(cls, path: str | Path) -> BM25Retriever:
        p = Path(path)
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        retriever = cls(k1=data.get("k1", 1.5), b=data.get("b", 0.75))
        retriever._avg_doc_len = data.get("avg_doc_len", 0.0)
        retriever._idf_cache = data.get("idf_cache", {})
        retriever._total_chunks = data.get("total_chunks", 0)
        retriever.sources_version = int(data.get("sources_version", 0))
        retriever._chunks = [
            KnowledgeChunk(content=c["content"], source=c.get("source", ""),
                           source_id=c.get("source_id", ""), score=c.get("score", 0.0))
            for c in data.get("chunks", [])
        ]
        from collections import Counter
        retriever._chunk_token_counts = [Counter(ct) for ct in data.get("token_counts", [])]
        return retriever
    def index(self, chunks: list[KnowledgeChunk]) -> None:
        super().index(chunks)
        if not self._chunks:
            return
        doc_lengths = [len(self._tokenize(c.content)) for c in self._chunks]
        self._avg_doc_len = sum(doc_lengths) / max(len(doc_lengths), 1)
        total_docs = len(self._chunks)
        for chunk_tokens in self._chunk_token_counts:
            for token in chunk_tokens:
                if token not in self._idf_cache:
                    docs_with_token = sum(1 for ct in self._chunk_token_counts if token in ct)
                    idf = math.log((total_docs - docs_with_token + 0.5) / (docs_with_token + 0.5) + 1.0)
                    self._idf_cache[token] = idf
    def add_chunks(self, chunks: list[KnowledgeChunk]) -> None:
        self.index(self._chunks + chunks)

    def rust_stats(self) -> dict[str, int]:
        """Rust sidecar 调用统计快照（透传 rust_scorer.get_stats）。"""
        return rust_scorer.get_stats()

    def _score_with_rust(
        self, query_counter: Counter
    ) -> list[tuple[float, int]] | None:
        """构造 compact payload 调 Rust sidecar；不可用 / 失败返回 None。"""
        if not self.use_rust:
            return None
        docs = [
            {"id": idx, "len": chunk_tokens.total(), "tf": dict(chunk_tokens)}
            for idx, chunk_tokens in enumerate(self._chunk_token_counts)
        ]
        result = rust_scorer.score_bm25(
            k1=self._k1,
            b=self._b,
            avg_doc_len=self._avg_doc_len,
            idf=self._idf_cache,
            query=list(query_counter.items()),
            docs=docs,
        )
        if result is None:
            return None
        return [(score, idx) for idx, score in result]

    def search(self, query: str, top_k: int = 5) -> RetrievalResult:
        if not self._chunks or not query.strip():
            return RetrievalResult(chunks=list(self._chunks), total_chunks=self._total_chunks)
        query_tokens = self._tokenize(query)
        if not query_tokens:
            return RetrievalResult(chunks=list(self._chunks), total_chunks=self._total_chunks)
        query_counter = Counter(query_tokens)
        scored = self._score_with_rust(query_counter)
        if scored is None:
            scored = []
            for idx, chunk_tokens in enumerate(self._chunk_token_counts):
                score = self._compute_score(
                    query_counter, chunk_tokens, self._chunks[idx].content
                )
                scored.append((score, idx))
        scored.sort(key=lambda x: x[0], reverse=True)
        result_chunks: list[KnowledgeChunk] = []
        for score, idx in scored[:top_k]:
            result_chunks.append(replace(self._chunks[idx], score=score))
        return RetrievalResult(chunks=result_chunks, total_chunks=self._total_chunks)

    def _compute_score(self, query_tokens: Counter, chunk_tokens: Counter, content: str) -> float:
        if not chunk_tokens or not self._avg_doc_len:
            return 0.0
        doc_len = chunk_tokens.total()
        score = 0.0
        for q_word in query_tokens:
            if q_word not in chunk_tokens:
                continue
            tf = chunk_tokens[q_word]
            idf = self._idf_cache.get(q_word, 1.0)
            numerator = tf * (self._k1 + 1)
            denominator = tf + self._k1 * (1 - self._b + self._b * doc_len / self._avg_doc_len)
            score += idf * numerator / max(denominator, 0.001)
        return score
