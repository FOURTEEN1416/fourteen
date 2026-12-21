"""v190 性能基线 / 复测 benchmark（工作流 B）。

用途
----
在隔离的临时 SQLite / 临时目录下复现 App BFF 后端热路径耗时，供优化前后对比。
**不联网、不打真实 LLM**：编排器挂一个假 LLM（即时返回），记忆 / 世界 / 知识
检索走真实本地实现。

用法
----
    python scripts/bench_v190.py baseline --reps 20
    python scripts/bench_v190.py optimized --reps 20
    python scripts/bench_v190.py report          # 读两份 JSON 出纯数据表 _compare_table.md

产物
----
    workspace/v190/<phase>.json     原始样本 + 统计
    workspace/v190/<phase>.md       人读摘要
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import platform
import statistics
import sys
import time
import traceback
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

OUT_DIR = REPO / "workspace" / "v190"
FIXTURE_DIR = OUT_DIR / "fixture"

CID = "default"
USER_ID = 1
SESSION_ID = f"{USER_ID}:app:seed0001"

# ── 环境隔离（必须在 import api.* 之前设置）──────────────────────────────


def _setup_env(fixture: Path) -> dict[str, str]:
    fixture.mkdir(parents=True, exist_ok=True)
    env = {
        "AI_GF_ENV": "dev",
        "JWT_SECRET": "bench-v190-secret-0123456789abcdef0123456789",
        "API_KEY_ENABLED": "false",
        "APP_DATABASE_URL": f"sqlite+aiosqlite:///{fixture / 'users.db'}",
        "AGF_APP_V1_DB": str(fixture / "app_v1.sqlite3"),
        "AGF_WORLD_DB": str(fixture / "world.sqlite3"),
        "AGF_GROUP_DB": str(fixture / "group.sqlite3"),
        "AI_GF_KNOWLEDGE_INDEX_DIR": str(fixture / "knowledge"),
    }
    for k, v in env.items():
        os.environ[k] = v
    return env


# ── 假编排器 / 假 LLM ─────────────────────────────────────────────────────


class _FakeLLM:
    """即时返回的假模型：不触网。只实现编排器实际调用的 chat / chat_stream。"""

    async def chat(self, *args: Any, **kwargs: Any) -> str:
        return "嗯，知道了。"

    async def chat_stream(self, *args: Any, **kwargs: Any):
        yield "嗯，知道了。"


class _FakeOrch:
    """最小编排器替身：暴露真实记忆服务 + 假 LLM + 知识检索。

    process_message 复刻主链的预 LLM 工作：记忆检索 + 最近历史 + 落历史；
    LLM 调用由假模型即时完成，测得的是后端预处理 / 后处理成本。
    """

    def __init__(self, memory: Any, rag: Any, persona: Any = None) -> None:
        self._memory = memory
        self.components: dict[str, Any] = {
            "memory": memory,
            "llm": _FakeLLM(),
            "rag": rag,
            "persona": persona,
        }

    async def process_message(
        self,
        text: str,
        *,
        session_id: str = "",
        message_type: str = "text",
        character_id: str = CID,
        user_id: int = USER_ID,
        attachments: list[Any] | None = None,
    ) -> dict[str, Any]:
        memory = self._memory
        # 与编排器同口径：并行检索（这里串行直调，检索彼此独立）
        memory.retrieve_context(
            query=text, session_id=session_id, top_k=5, character_id=character_id
        )
        if hasattr(memory, "get_chat_context"):
            memory.get_chat_context(session_id=session_id, character_id=character_id)
        reply = await self.components["llm"].chat(messages=[])
        memory.write_chat_history_sync(
            user_msg=text,
            reply=reply,
            session_id=session_id,
            character_id=character_id,
        )
        return {"reply": reply, "emotion": None}


# ── 统计 ──────────────────────────────────────────────────────────────────


@dataclass
class CaseResult:
    samples: list[float] = field(default_factory=list)
    note: str = ""

    def stats(self) -> dict[str, Any]:
        s = sorted(self.samples)
        if not s:
            return {"n": 0}
        def pct(p: float) -> float:
            if len(s) == 1:
                return s[0]
            k = (len(s) - 1) * p
            lo = int(k)
            hi = min(lo + 1, len(s) - 1)
            return s[lo] + (s[hi] - s[lo]) * (k - lo)
        return {
            "n": len(s),
            "mean_ms": round(statistics.fmean(s), 3),
            "p50_ms": round(pct(0.50), 3),
            "p95_ms": round(pct(0.95), 3),
            "min_ms": round(min(s), 3),
            "max_ms": round(max(s), 3),
            "stdev_ms": round(statistics.stdev(s), 3) if len(s) > 1 else 0.0,
        }


# ── 夹具播种 ───────────────────────────────────────────────────────────────


def _seed_memory(sm: Any) -> None:
    """结构化记忆：30 对对话 + 20 条事实，归属 user 1 / default。"""
    pairs: list[tuple[str, str]] = []
    for i in range(30):
        pairs.append(("user", f"第 {i + 1} 轮：今晚打算聊点什么话题呢"))
        pairs.append(("assistant", f"第 {i + 1} 轮回复：我在听，你慢慢说就好"))
    with sm.get_connection(write=True) as conn:
        for role, content in pairs:
            conn.execute(
                "INSERT INTO chat_history(role, content, session_id, character_id, user_key) "
                "VALUES(?,?,?,?,?)",
                (role, content, SESSION_ID, CID, str(USER_ID)),
            )
        for i in range(20):
            conn.execute(
                "INSERT INTO user_facts(fact, category, confidence, source, user_key) "
                "VALUES(?,?,?,?,?)",
                (f"记住的事实第 {i + 1} 条：用户喜欢清淡的口味", "preference", 0.8, "bench", str(USER_ID)),
            )


def _seed_knowledge(rag: Any) -> None:
    from shisi.knowledge.retriever import KnowledgeChunk

    chunks = [
        KnowledgeChunk(content=f"知识条目 {i + 1}：用户晚饭偏好清淡蔬菜，少辣，常吃番茄炒蛋和清蒸鱼",
                       source="bench", source_id=f"bench-{i}")
        for i in range(12)
    ]
    try:
        rag.upsert_source(CID, "bench", "bench", "v1", chunks)
    except Exception:
        # 回退：直接灌 retriever 索引
        with contextlib.suppress(Exception):
            rag.ensure_index(CID)
            for _ in chunks:
                rag._retrievers.setdefault(CID, None)


def _seed_world(svc: Any) -> None:
    """世界账本：先 settle 补离线事件，再补若干人工事件。"""
    with contextlib.suppress(Exception):
        svc.settle(USER_ID, CID)
    for i in range(12):
        with contextlib.suppress(Exception):
            svc.append_event(
                USER_ID,
                actors=[f"character:{CID}"],
                witnesses=[f"user:{USER_ID}"],
                loc="home",
                action="日常",
                cause=f"日常琐事第 {i + 1} 件",
                effect="日子照常过",
                salience=0.4,
                character_id=CID,
            )


# ── 主流程 ────────────────────────────────────────────────────────────────


async def _run_phase(phase: str, reps: int, warmup: int) -> dict[str, Any]:
    fixture = FIXTURE_DIR / phase
    if fixture.exists():
        import shutil

        shutil.rmtree(fixture)
    env = _setup_env(fixture)

    import httpx

    from api.app_factory import create_api_app
    from api.app_v1 import API_PREFIX
    from api.database import init_db
    from api.deps import deps
    from shisi.application.memory_service import ShisiMemoryService
    from shisi.knowledge.character_knowledge_service import get_knowledge_service

    t0 = time.perf_counter()
    await init_db()
    app = create_api_app()
    bootstrap_ms = (time.perf_counter() - t0) * 1000

    # 真实记忆服务（临时 sqlite.db）+ 知识服务（临时索引目录）
    memory = ShisiMemoryService(
        db_path=str(fixture / "sqlite.db"),
        chroma_path=None,
        working_limit=20,
        retrieval_timeout=1.0,
    )
    rag = get_knowledge_service()

    # 播种
    _seed_memory(memory.structured_memory)
    _seed_knowledge(rag)

    from world import service as world_svc

    _seed_world(world_svc)

    persona: Any = None
    persona_note = ""
    try:
        from my_character.character_config import ConfigLoader
        from shisi.application.persona_service import PersonaService

        persona = PersonaService(
            config_loader=ConfigLoader(config_dir="config"),
            llm_gateway=None,
            emotion_engine=None,
        )
    except Exception as exc:  # noqa: BLE001
        persona = None
        persona_note = f"persona 构造不可用: {type(exc).__name__}: {exc}"

    orch = _FakeOrch(memory, rag, persona)
    deps.set_deps(orch=orch)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://bench"
    ) as client:
        # 注册账号取 token
        reg = await client.post(
            f"{API_PREFIX}/account/register",
            json={
                "login": f"bench_{phase}@example.com",
                "username": f"bench_{phase}",
                "password": "Passw0rd!123",
                "display_name": "bench",
            },
        )
        if reg.status_code != 200:
            raise RuntimeError(f"注册失败: {reg.status_code} {reg.text[:200]}")
        token = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 授予协议同意（写路径 require_consent 前置）
        from api.consent import CURRENT_AGREEMENT_VERSION

        cs = await client.post(
            f"{API_PREFIX}/me/consent",
            headers=headers,
            json={"agreement_version": CURRENT_AGREEMENT_VERSION},
        )
        if cs.status_code not in (200, 201):
            raise RuntimeError(f"consent 失败: {cs.status_code} {cs.text[:160]}")

        async def http_get(path: str) -> None:
            r = await client.get(f"{API_PREFIX}{path}", headers=headers)
            if r.status_code >= 500:
                raise RuntimeError(f"GET {path} -> {r.status_code} {r.text[:160]}")

        send_status: list[int] = []

        async def http_post_send(rep: int) -> None:
            r = await client.post(
                f"{API_PREFIX}/chat/{CID}/messages",
                headers=headers,
                json={
                    "text": "晚饭吃什么",
                    "client_msg_id": f"bench-{phase}-{rep}",
                    "message_type": "text",
                },
            )
            send_status.append(r.status_code)
            if r.status_code >= 500:
                raise RuntimeError(f"POST send -> {r.status_code} {r.text[:160]}")

        cases: dict[str, Callable[[], Coroutine[Any, Any, Any]]] = {
            "me_settings": lambda: http_get("/me/settings"),
            "thread_load": lambda: http_get(f"/chat/{CID}/thread?limit=30"),
            "world_now": lambda: http_get(f"/world/{CID}/now"),
            "world_life": lambda: http_get(f"/world/{CID}/life"),
            "world_replay": lambda: http_get(f"/world/{CID}/replay?limit=30"),
            "moments_feed": lambda: http_get("/moments?limit=20"),
            "memories_list": lambda: http_get("/memories?limit=20"),
            "knowledge_list": lambda: http_get("/knowledge"),
            "global_search": lambda: http_get("/search?q=番茄&limit=20"),
        }

        # 直调用例（不走 HTTP）
        def _memory_retrieve() -> None:
            memory.retrieve_context(
                query="晚饭吃什么", session_id=SESSION_ID, top_k=5, character_id=CID
            )

        def _memory_history() -> None:
            memory.get_chat_context(session_id=SESSION_ID, character_id=CID)

        def _knowledge_search() -> None:
            rag.search(CID, "晚饭吃什么", top_k=5)

        def _world_now_direct() -> None:
            world_svc.now_view(USER_ID, CID)

        direct_cases: dict[str, Callable[[], None]] = {
            "memory_retrieve": _memory_retrieve,
            "memory_history": _memory_history,
            "knowledge_search": _knowledge_search,
            "world_now_direct": _world_now_direct,
        }

        if persona is not None:
            def _prompt_build() -> None:
                persona.build_system_prompt(
                    emotion_state=None,
                    memory_context={},
                    rag_context="",
                    chat_summary="",
                    world_info="",
                    character_id=CID,
                    user_message="晚饭吃什么",
                    capability_flags={"memory_recall": True, "voice_enabled": False, "tools_inline": False},
                    reply_mode="on",
                    character_card=None,
                )

            direct_cases["prompt_build"] = _prompt_build
        else:
            direct_cases["prompt_build"] = lambda: None  # skipped

        all_names = list(cases) + list(direct_cases) + ["send_message"]
        results: dict[str, CaseResult] = {k: CaseResult() for k in all_names}

        # 预热
        for _ in range(warmup):
            for fn in cases.values():
                await fn()
            for fn in direct_cases.values():
                fn()
            await http_post_send(-1)

        # 复测
        for rep in range(reps):
            for name, fn in cases.items():
                t = time.perf_counter()
                await fn()
                results[name].samples.append((time.perf_counter() - t) * 1000)
            for name, fn in direct_cases.items():
                t = time.perf_counter()
                fn()
                results[name].samples.append((time.perf_counter() - t) * 1000)
            t = time.perf_counter()
            await http_post_send(rep)
            results["send_message"].samples.append((time.perf_counter() - t) * 1000)

    payload: dict[str, Any] = {
        "meta": {
            "phase": phase,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "machine": platform.machine(),
            "reps": reps,
            "warmup": warmup,
            "bootstrap_app_ms": round(bootstrap_ms, 3),
            "env": env,
            "fixture": str(fixture),
            "persona_note": persona_note,
            "send_status": send_status,
        },
        "cases": {name: {"stats": r.stats(), "note": r.note} for name, r in results.items()},
    }
    return payload


def _write_outputs(payload: dict[str, Any]) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    phase = payload["meta"]["phase"]
    json_path = OUT_DIR / f"{phase}.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        f"# v190 {phase} 性能基线摘要",
        "",
        f"- Python: {payload['meta']['python']} / {payload['meta']['platform']}",
        f"- reps={payload['meta']['reps']} warmup={payload['meta']['warmup']}",
        f"- `create_api_app` 冷启动: **{payload['meta']['bootstrap_app_ms']} ms**",
        f"- 夹具目录: `{payload['meta']['fixture']}`",
        "",
        "| 用例 | n | mean ms | p50 ms | p95 ms | min | max |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, case in payload["cases"].items():
        st = case["stats"]
        if st.get("n", 0) == 0:
            lines.append(f"| {name} | 0 | — 跳过: {case.get('note') or payload['meta']['persona_note']} |")
            continue
        lines.append(
            f"| {name} | {st['n']} | {st['mean_ms']} | {st['p50_ms']} | "
            f"{st['p95_ms']} | {st['min_ms']} | {st['max_ms']} |"
        )
    (OUT_DIR / f"{phase}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


async def _report() -> None:
    baseline = json.loads((OUT_DIR / "baseline.json").read_text(encoding="utf-8"))
    opt_path = OUT_DIR / "optimized.json"
    if not opt_path.exists():
        raise SystemExit("optimized.json 不存在，先跑 optimized 阶段")
    opt = json.loads(opt_path.read_text(encoding="utf-8"))

    lines = [
        "# v190 优化前后对比（工作流 B）",
        "",
        f"- 基线 bootstrap: {baseline['meta']['bootstrap_app_ms']} ms；优化后 bootstrap: {opt['meta']['bootstrap_app_ms']} ms",
        "",
        "| 用例 | 基线 mean ms | 优化 mean ms | 倍数 | 基线 p95 | 优化 p95 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name in baseline["cases"]:
        b = baseline["cases"][name]["stats"]
        o = opt["cases"].get(name, {}).get("stats", {})
        if not b.get("n"):
            continue
        ratio = round(b["mean_ms"] / o["mean_ms"], 2) if o.get("mean_ms") else None
        lines.append(
            f"| {name} | {b['mean_ms']} | {o.get('mean_ms', '—')} | "
            f"{ratio if ratio is not None else '—'} | {b['p95_ms']} | {o.get('p95_ms', '—')} |"
        )
    # 注意：详细交付报告为 B_perf_report.md（人工撰写，含语义/风险/未达成项）；
    # 本内置 report 仅生成纯数据表到 _compare_table.md，避免覆盖详细报告。
    (OUT_DIR / "_compare_table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("report ->", OUT_DIR / "_compare_table.md")


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["baseline", "optimized", "report"])
    parser.add_argument("--reps", type=int, default=20)
    parser.add_argument("--warmup", type=int, default=3)
    args = parser.parse_args()

    if args.phase == "report":
        asyncio.run(_report())
        return

    payload = asyncio.run(_run_phase(args.phase, args.reps, args.warmup))
    _write_outputs(payload)
    print(f"done: {args.phase} -> {OUT_DIR / f'{args.phase}.json'}")
    for name, case in payload["cases"].items():
        st = case["stats"]
        if st.get("n"):
            print(f"  {name:18s} mean={st['mean_ms']:8.3f}ms p95={st['p95_ms']:8.3f}ms")


if __name__ == "__main__":
    main()
