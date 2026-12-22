"""BM25 Python 循环 vs Rust sidecar（agf-scorer）基准脚本。

生成合成语料（默认 2000 文档 × 20 词），对比：
- Python 路径：``BM25Retriever.search`` 内 ``_compute_score`` 逐文档循环；
- Rust 路径：同一检索器经 ``rust_scorer`` 调本地 sidecar（含进程内 HTTP 开销）。

用法：
    python scripts/bench_rust_scorer.py [--docs 2000] [--tokens 20] \
        [--queries 20] [--rounds 5] [--bind 127.0.0.1:8767]

sidecar 来源顺序：
1. 本机 release 二进制 ``rust/agf-scorer/target/release/agf-scorer(.exe)``，
   脚本自动拉起；
2. 环境变量 ``AGF_RUST_SCORER_URL`` 指向的已运行 sidecar；
3. 都没有则 Rust 列标记 skipped，不报错。
"""

from __future__ import annotations

import argparse
import os
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from shisi.knowledge import rust_scorer  # noqa: E402
from shisi.knowledge.retriever import BM25Retriever, KnowledgeChunk  # noqa: E402

VOCAB = [
    "星轨",
    "码头",
    "临海",
    "帆船",
    "天文",
    "雨林",
    "鸟类",
    "观鸟",
    "雪山",
    "徒步",
    "营地",
    "夜里",
    "海平",
    "岬角",
    "灯塔",
    "潮汐",
    "珊瑚",
    "沙滩",
    "贝壳",
    "落日",
    "晨雾",
    "松林",
    "溪流",
    "山谷",
    "草甸",
    "野花",
    "蜜蜂",
    "蝴蝶",
    "溪流",
    "岩石",
    "港湾",
    "轮渡",
    "渔人",
    "渔网",
    "海风",
    "浪花",
    "礁石",
    "海盐",
    "船舱",
    "锚链",
    "森林",
    "苔藓",
    "露珠",
    "晨露",
    "晚霞",
    "星空",
    "银河",
    "彗星",
    "流星",
    "月影",
    "湖泊",
    "芦苇",
    "白鹭",
    "野鸭",
    "浮萍",
    "睡莲",
    "蜻蜓",
    "青蛙",
    "莲藕",
    "菱角",
    "古镇",
    "石板",
    "巷弄",
    "茶馆",
    "说书",
    "灯笼",
    "戏台",
    "庙会",
    "糖果",
    "年画",
    "车站",
    "铁轨",
    "远方",
    "行囊",
    "明信片",
    "邮票",
    "信封",
    "旅伴",
    "地图",
    "指南针",
    "书籍",
    "笔记",
    "手稿",
    "印章",
    "书签",
    "书架",
    "台灯",
    "咖啡",
    "麦茶",
    "饼干",
    "音乐",
    "琴弦",
    "鼓点",
    "合唱",
    "乐谱",
    "舞蹈",
    "裙摆",
    "节拍",
    "旋律",
    "和声",
    "实验室",
    "试管",
    "晶体",
    "数据",
    "模型",
    "算法",
    "向量",
    "检索",
    "记忆",
    "知识",
]


def build_corpus(n_docs: int, tokens_per_doc: int, seed: int) -> list[KnowledgeChunk]:
    rng = random.Random(seed)
    chunks: list[KnowledgeChunk] = []
    for i in range(n_docs):
        words = [rng.choice(VOCAB) for _ in range(tokens_per_doc)]
        chunks.append(KnowledgeChunk(content=" ".join(words), source=f"doc-{i}"))
    return chunks


def make_queries(n_queries: int, seed: int) -> list[str]:
    rng = random.Random(seed + 1)
    queries: list[str] = []
    for _ in range(n_queries):
        k = rng.choice((2, 2, 3))
        queries.append(" ".join(rng.sample(VOCAB, k)))
    return queries


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    pos = (len(ordered) - 1) * pct / 100.0
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def ensure_sidecar(bind: str) -> tuple[subprocess.Popen | None, str | None]:
    exe_dir = REPO_ROOT / "rust" / "agf-scorer" / "target" / "release"
    binary = next(
        (exe_dir / name for name in ("agf-scorer.exe", "agf-scorer") if (exe_dir / name).exists()),
        None,
    )
    if binary is not None:
        proc = subprocess.Popen(
            [str(binary)],
            env={**os.environ, "AGF_SCORER_BIND": bind},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        base = f"http://{bind}"
        for _ in range(50):
            try:
                import httpx

                if httpx.get(f"{base}/health", timeout=0.5).status_code == 200:
                    return proc, base
            except httpx.HTTPError:
                time.sleep(0.1)
        raise RuntimeError("sidecar 启动超时")
    url = os.environ.get("AGF_RUST_SCORER_URL")
    if url:
        return None, url
    return None, None


def benchmark_python(retriever: BM25Retriever, queries: list[str], rounds: int) -> list[float]:
    latencies: list[float] = []
    for _ in range(rounds):
        for query in queries:
            start = time.perf_counter()
            retriever.search(query, top_k=10)
            latencies.append((time.perf_counter() - start) * 1000.0)
    return latencies


def benchmark_rust(retriever: BM25Retriever, queries: list[str], rounds: int) -> list[float]:
    latencies: list[float] = []
    for _ in range(rounds):
        for query in queries:
            start = time.perf_counter()
            retriever.search(query, top_k=10)
            latencies.append((time.perf_counter() - start) * 1000.0)
    return latencies


def agreement_check(retriever: BM25Retriever, queries: list[str], base_url: str) -> dict[str, float]:
    """比对 Rust 与 Python 逐文档分数，返回最大绝对差与 top10 一致率。"""
    import httpx

    rust_scorer.reset_stats()
    max_diff = 0.0
    top10_match = 0
    checked = 0
    for query in queries[:5]:
        query_counter = retriever._tokenize(query)
        from collections import Counter

        qc = Counter(query_counter)
        docs = [{"id": idx, "len": ct.total(), "tf": dict(ct)} for idx, ct in enumerate(retriever._chunk_token_counts)]
        payload = {
            "k1": retriever._k1,
            "b": retriever._b,
            "avg_doc_len": retriever._avg_doc_len,
            "idf": retriever._idf_cache,
            "query": list(qc.items()),
            "docs": docs,
        }
        resp = httpx.post(f"{base_url}/bm25/score", json=payload, timeout=1.0)
        resp.raise_for_status()
        rust_scores = {item["id"]: item["score"] for item in resp.json()["scores"]}
        py_scores = {
            idx: retriever._compute_score(qc, ct, retriever._chunks[idx].content)
            for idx, ct in enumerate(retriever._chunk_token_counts)
        }
        for idx, py_score in py_scores.items():
            max_diff = max(max_diff, abs(py_score - rust_scores.get(idx, 0.0)))
        py_top10 = [idx for _, idx in sorted(py_scores.items(), key=lambda x: x[1], reverse=True)[:10]]
        rust_top10 = [idx for _, idx in sorted(rust_scores.items(), key=lambda x: x[1], reverse=True)[:10]]
        top10_match += int(py_top10 == rust_top10)
        checked += 1
    return {"max_abs_diff": max_diff, "top10_match": top10_match, "checked": checked}


def fmt(values: list[float]) -> str:
    if not values:
        return "skipped"
    return (
        f"n={len(values)} mean={statistics.fmean(values):.3f}ms "
        f"p50={percentile(values, 50):.3f}ms p95={percentile(values, 95):.3f}ms "
        f"max={max(values):.3f}ms"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Rust scorer sidecar 基准")
    parser.add_argument("--docs", type=int, default=2000)
    parser.add_argument("--tokens", type=int, default=20)
    parser.add_argument("--queries", type=int, default=20)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--bind", default="127.0.0.1:8767")
    args = parser.parse_args()

    chunks = build_corpus(args.docs, args.tokens, seed=7)
    retriever = BM25Retriever()
    retriever.index(chunks)
    queries = make_queries(args.queries, seed=7)

    py_latencies = benchmark_python(retriever, queries, args.rounds)

    proc, base_url = ensure_sidecar(args.bind)
    rust_latencies: list[float] = []
    agreement: dict[str, float] = {}
    if base_url is not None:
        retriever.use_rust = True
        rust_latencies = benchmark_rust(retriever, queries, args.rounds)
        agreement = agreement_check(retriever, queries, base_url)
        retriever.use_rust = False

    print("# BM25 打分基准（Python 循环 vs Rust sidecar）")
    print()
    print(f"- 语料：{args.docs} 文档 × {args.tokens} 词；查询 {args.queries} 条；轮次 {args.rounds}")
    print(f"- Python 路径：{fmt(py_latencies)}")
    print(f"- Rust 路径：{fmt(rust_latencies)}")
    if agreement:
        print(
            f"- 一致性：max_abs_diff={agreement['max_abs_diff']:.2e}；"
            f"top10 一致 {agreement['top10_match']}/{agreement['checked']}"
        )
    if proc is not None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    return 0


if __name__ == "__main__":
    sys.exit(main())
