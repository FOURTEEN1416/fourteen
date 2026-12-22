"""Rust BM25 sidecar 适配层与 BM25Retriever 分支测试。

纪律：
- 测试环境默认无 ``AGF_RUST_SCORER_URL`` / ``AGF_RUST_SCORER_ENABLED``，
  走纯 Python 路径，既有行为不变；
- 成功 / 失败分支用替身客户端验证，不依赖 cargo 构建；
- 若本机已存在 release 二进制，额外做一次真实 HTTP 回环打分对照，否则跳过。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
import pytest

from shisi.knowledge import rust_scorer
from shisi.knowledge.retriever import BM25Retriever, KnowledgeChunk

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_retriever() -> BM25Retriever:
    chunks = [
        KnowledgeChunk(content="星轨学院临海码头看船", source="s1"),
        KnowledgeChunk(content="雨林鸟类观察清晨观鸟", source="s2"),
        KnowledgeChunk(content="雪山徒步营地夜里看星", source="s3"),
    ]
    retriever = BM25Retriever()
    retriever.index(chunks)
    return retriever


class _FakeResp:
    def __init__(self, status_code: int, body: dict[str, Any]) -> None:
        self.status_code = status_code
        self._body = body

    def json(self) -> dict[str, Any]:
        return self._body


class _FakeClient:
    """记录 post 调用参数的替身 httpx.Client。"""

    def __init__(self, resp: _FakeResp | Exception) -> None:
        self._resp = resp
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, json: dict[str, Any], headers: dict[str, str]) -> _FakeResp:
        self.calls.append({"url": url, "json": json, "headers": headers})
        if isinstance(self._resp, Exception):
            raise self._resp
        return self._resp


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGF_RUST_SCORER_URL", raising=False)
    monkeypatch.delenv("AGF_RUST_SCORER_ENABLED", raising=False)
    monkeypatch.delenv("AGF_SCORER_TOKEN", raising=False)
    rust_scorer.reset_stats()


def test_default_env_is_disabled_and_returns_none() -> None:
    assert not rust_scorer.is_configured()
    result = rust_scorer.score_bm25(k1=1.5, b=0.75, avg_doc_len=10.0, idf={"猫": 1.2}, query=[("猫", 1)], docs=[])
    assert result is None
    stats = rust_scorer.get_stats()
    assert stats == {"rust_calls": 0, "rust_fallbacks": 0, "rust_errors": 0}


def test_adapter_success_posts_payload_and_returns_scores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGF_RUST_SCORER_URL", "http://127.0.0.1:8766")
    fake = _FakeClient(
        _FakeResp(
            200,
            {"scores": [{"id": 2, "score": 9.9}, {"id": 0, "score": 1.1}]},
        )
    )
    monkeypatch.setattr(rust_scorer, "_client_get", lambda: fake)

    idf = {"猫": 1.234}
    query = [("猫", 1)]
    docs = [{"id": 0, "len": 10, "tf": {"猫": 2}}, {"id": 2, "len": 5, "tf": {"猫": 1}}]
    result = rust_scorer.score_bm25(k1=1.5, b=0.75, avg_doc_len=10.0, idf=idf, query=query, docs=docs)

    assert result == [(2, 9.9), (0, 1.1)]
    assert len(fake.calls) == 1
    # sidecar 根地址需自动补 /bm25/score（生产 env 写 http://127.0.0.1:8766）
    assert fake.calls[0]["url"] == "http://127.0.0.1:8766/bm25/score"
    payload = fake.calls[0]["json"]
    assert payload["k1"] == 1.5
    assert payload["b"] == 0.75
    assert payload["avg_doc_len"] == 10.0
    assert payload["idf"] == idf
    assert payload["query"] == [["猫", 1]]
    assert payload["docs"] == docs
    stats = rust_scorer.get_stats()
    assert stats["rust_calls"] == 1
    assert stats["rust_errors"] == 0
    assert stats["rust_fallbacks"] == 0


def test_adapter_non_2xx_falls_back_without_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGF_RUST_SCORER_URL", "http://127.0.0.1:8766")
    fake = _FakeClient(_FakeResp(500, {"error": "boom"}))
    monkeypatch.setattr(rust_scorer, "_client_get", lambda: fake)

    result = rust_scorer.score_bm25(k1=1.5, b=0.75, avg_doc_len=10.0, idf={}, query=[], docs=[])
    assert result is None
    stats = rust_scorer.get_stats()
    assert stats["rust_calls"] == 1
    assert stats["rust_errors"] == 1
    assert stats["rust_fallbacks"] == 1


def test_adapter_transport_error_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGF_RUST_SCORER_ENABLED", "1")
    fake = _FakeClient(httpx.ConnectError("refused"))
    monkeypatch.setattr(rust_scorer, "_client_get", lambda: fake)

    result = rust_scorer.score_bm25(k1=1.5, b=0.75, avg_doc_len=10.0, idf={}, query=[], docs=[])
    assert result is None
    stats = rust_scorer.get_stats()
    assert stats["rust_errors"] == 1
    assert stats["rust_fallbacks"] == 1


def test_retriever_rust_branch_builds_compact_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGF_RUST_SCORER_URL", "http://127.0.0.1:8766")
    retriever = _make_retriever()

    captured: dict[str, Any] = {}

    def _fake_score_bm25(**kwargs: Any) -> list[tuple[int, float]]:
        captured.update(kwargs)
        return [(2, 9.9), (0, 1.1), (1, 0.2)]

    monkeypatch.setattr(rust_scorer, "score_bm25", _fake_score_bm25)
    result = retriever.search("雨林鸟类", top_k=3)

    assert [chunk.source for chunk in result.chunks] == ["s3", "s1", "s2"]
    assert captured["k1"] == retriever._k1
    assert captured["b"] == retriever._b
    assert captured["avg_doc_len"] == retriever._avg_doc_len
    assert captured["idf"] == retriever._idf_cache
    # query 为 (词, q_count) 列表（适配器序列化为 [词, q_count]）
    query_items = captured["query"]
    assert isinstance(query_items, list)
    assert all(isinstance(pair, (list, tuple)) and len(pair) == 2 for pair in query_items)
    # docs 只带 id / len / tf，len 等于词项计数 total()
    docs = captured["docs"]
    assert len(docs) == len(retriever._chunk_token_counts)
    for idx, doc in enumerate(docs):
        counter = retriever._chunk_token_counts[idx]
        assert doc["id"] == idx
        assert doc["len"] == counter.total()
        assert doc["tf"] == dict(counter)


def test_retriever_fallback_matches_python_baseline() -> None:
    retriever = _make_retriever()
    query_tokens = retriever._tokenize("雨林鸟类")
    query_counter = Counter(query_tokens)

    expected: list[tuple[float, int]] = []
    for idx, chunk_tokens in enumerate(retriever._chunk_token_counts):
        score = retriever._compute_score(query_counter, chunk_tokens, retriever._chunks[idx].content)
        expected.append((score, idx))
    expected.sort(key=lambda x: x[0], reverse=True)

    result = retriever.search("雨林鸟类", top_k=3)
    assert [chunk.score for chunk in result.chunks] == [score for score, _ in expected]
    assert [chunk.source for chunk in result.chunks] == [retriever._chunks[idx].source for _, idx in expected]


def _release_binary() -> Path | None:
    exe = REPO_ROOT / "rust" / "agf-scorer" / "target" / "release"
    candidates = [exe / "agf-scorer.exe", exe / "agf-scorer"]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def test_real_sidecar_roundtrip_matches_python_reference() -> None:
    binary = _release_binary()
    if binary is None:
        pytest.skip("agf-scorer release 二进制未构建（cargo build --release 后再跑）")

    proc = subprocess.Popen(
        [str(binary)],
        env={**os.environ, "AGF_SCORER_BIND": "127.0.0.1:8767"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        base = "http://127.0.0.1:8767"
        healthy = False
        for _ in range(50):
            try:
                health = httpx.get(f"{base}/health", timeout=0.5)
                if health.status_code == 200:
                    healthy = True
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        assert healthy, "sidecar 未在预期时间内启动"

        payload = {
            "k1": 1.5,
            "b": 0.75,
            "avg_doc_len": 10.0,
            "idf": {"猫": 1.234},
            "query": [["猫", 1]],
            "docs": [
                {"id": 0, "len": 10, "tf": {"猫": 2}},
                {"id": 1, "len": 5, "tf": {"猫": 1}},
            ],
        }
        resp = httpx.post(f"{base}/bm25/score", json=payload, timeout=1.0)
        assert resp.status_code == 200, resp.text
        scores = {item["id"]: item["score"] for item in resp.json()["scores"]}

        # Python 参考值：doc0 = 1.234*5/3.5；doc1 = 1.234*2.5/1.9375
        assert abs(scores[0] - 1.234 * 5.0 / 3.5) < 1e-9
        assert abs(scores[1] - 1.234 * 2.5 / 1.9375) < 1e-9
        # 降序：doc0 分数高于 doc1
        assert scores[0] > scores[1]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
