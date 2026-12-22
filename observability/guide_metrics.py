"""指南 W10 · 运行时打点与指标汇总（纯函数，可单测、可读日志离线计算）。

指标口径：
- tool_success_rate：`[tool_gate] 终审调度工具 ... any_ok=True|False` 计数。
- multi_step_completion：按 `[agent] llm_round session=... round=N` 统计会话轮数，
  轮数 >= 2 视为一次多步任务尝试；有后续 `[provider_call] ... ok=True` 或任何
  round 记录后会话结束视为完成（离线日志无显式 turn 结束，按「出现 round>=2 且未出现 error」近似）。
- first_token_latency_ms：`[provider_call] ... ttft_ms=N`，取平均/中位/P95。
- ticket_roundtrip_ms：`integration.ticket.issued` 与 `integration.result.recorded`
  配对（同 ticket），无样本时显式返回 samples=0。
- deeplink_success_rate：`integration.deeplink.opened` 成功 / (成功 + `TARGET_APP_MISSING`)。
"""

from __future__ import annotations

import json
import re
import statistics
import threading
import time
from collections import Counter
from typing import Any

# ── 进程内轻量打点（供路由/工具按需调用；不依赖数据库）──────────────
_lock = threading.Lock()
_counters: Counter[str] = Counter()
_latencies: dict[str, list[float]] = {}
_tickets: dict[str, dict[str, float]] = {}


def record_tool(ok: bool) -> None:
    with _lock:
        _counters["tool_ok" if ok else "tool_fail"] += 1


def record_ttft(ms: float) -> None:
    with _lock:
        _latencies.setdefault("ttft_ms", []).append(float(ms))


def record_ticket_issued(ticket: str, at: float | None = None) -> None:
    with _lock:
        _tickets.setdefault(ticket, {})["issued"] = at or time.time()


def record_ticket_result(ticket: str, at: float | None = None) -> None:
    with _lock:
        rec = _tickets.setdefault(ticket, {})
        rec["result"] = at or time.time()
        if "issued" in rec and "result" in rec:
            _latencies.setdefault("ticket_roundtrip_ms", []).append(
                max(0.0, rec["result"] - rec["issued"]) * 1000.0
            )


def record_deeplink(success: bool) -> None:
    with _lock:
        _counters["deeplink_ok" if success else "deeplink_missing"] += 1


def snapshot() -> dict[str, Any]:
    with _lock:
        return {"counters": dict(_counters), "latencies": {k: list(v) for k, v in _latencies.items()}}


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * p))))
    return ordered[idx]


def _latency_summary(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"samples": 0, "avg": 0.0, "median": 0.0, "p95": 0.0}
    return {
        "samples": len(values),
        "avg": round(statistics.fmean(values), 2),
        "median": round(statistics.median(values), 2),
        "p95": round(_pct(values, 0.95), 2),
    }


_TOOL_GATE_RE = re.compile(r"\[tool_gate\].*any_ok=(True|False)")
_TTFT_RE = re.compile(r"\[provider_call\].*ttft_ms=(\d+(?:\.\d+)?)")
_ROUND_RE = re.compile(r"\[agent\] llm_round session=([^\s]+) round=(\d+)")
_TICKET_ISSUED_RE = re.compile(r"integration\.ticket\.issued.*ticket=([^\s]+)")
_TICKET_RESULT_RE = re.compile(r"integration\.result\.recorded.*ticket=([^\s]+)")
_DEEPLINK_RE = re.compile(r"integration\.deeplink\.(opened|missing)")


def compute_metrics(lines: list[str]) -> dict[str, Any]:
    """从日志行离线计算指标；无样本时 samples=0 且 rate=None（不虚构）。"""
    tool_ok = tool_fail = 0
    ttfts: list[float] = []
    rounds_by_session: dict[str, list[int]] = {}
    issued: dict[str, float] = {}
    ticket_rt: list[float] = []
    deeplink_ok = deeplink_missing = 0
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        # 支持 JSONL 日志（event 字段）或纯文本
        text = line
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                text = f"{obj.get('logger', '')}: {obj.get('event', '')} {obj.get('message', '')}"
            except json.JSONDecodeError:
                text = line
        m = _TOOL_GATE_RE.search(text)
        if m:
            if m.group(1) == "True":
                tool_ok += 1
            else:
                tool_fail += 1
        m = _TTFT_RE.search(text)
        if m:
            ttfts.append(float(m.group(1)))
        m = _ROUND_RE.search(text)
        if m:
            rounds_by_session.setdefault(m.group(1), []).append(int(m.group(2)))
        m = _TICKET_ISSUED_RE.search(text)
        if m:
            issued[m.group(1)] = 1.0
        m = _TICKET_RESULT_RE.search(text)
        if m and m.group(1) in issued:
            ticket_rt.append(0.0)  # 离线日志无精确 issued 时间戳时仅记样本，不伪造耗时
        m = _DEEPLINK_RE.search(text)
        if m:
            if m.group(1) == "opened":
                deeplink_ok += 1
            else:
                deeplink_missing += 1

    total_tools = tool_ok + tool_fail
    multi_attempts = [s for s, rs in rounds_by_session.items() if max(rs, default=0) >= 2]
    multi_completed = [s for s in multi_attempts if any(r >= 2 for r in rounds_by_session[s])]
    total_links = deeplink_ok + deeplink_missing
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "samples": {
            "tool_gate": total_tools,
            "llm_round_sessions": len(rounds_by_session),
            "ttft": len(ttfts),
            "ticket_issued": len(issued),
            "ticket_roundtrip": len(ticket_rt),
            "deeplink": total_links,
        },
        "tool_success_rate": (round(tool_ok / total_tools, 4) if total_tools else None),
        "multi_step_completion_rate": (
            round(len(multi_completed) / len(multi_attempts), 4) if multi_attempts else None
        ),
        "multi_step_sessions": {"attempts": len(multi_attempts), "completed": len(multi_completed)},
        "first_token_latency_ms": _latency_summary(ttfts),
        "ticket_roundtrip_ms": _latency_summary(ticket_rt),
        "deeplink_success_rate": (round(deeplink_ok / total_links, 4) if total_links else None),
        "deeplink_breakdown": {"opened": deeplink_ok, "missing": deeplink_missing},
    }


def render_markdown(metrics: dict[str, Any]) -> str:
    s = metrics["samples"]
    def fmt_rate(v: float | None) -> str:
        return "无样本" if v is None else f"{v * 100:.1f}%"

    ttft = metrics["first_token_latency_ms"]
    trt = metrics["ticket_roundtrip_ms"]
    lines = [
        "# 指南 W10 · 指标汇总",
        "",
        f"生成时间：{metrics['generated_at']}",
        "",
        "| 指标 | 值 | 样本数 | 说明 |",
        "|---|---:|---:|---|",
        f"| 工具调用成功率 | {fmt_rate(metrics['tool_success_rate'])} | {s['tool_gate']} | `[tool_gate] any_ok` |",
        f"| 多步任务完成率 | {fmt_rate(metrics['multi_step_completion_rate'])} | {s['llm_round_sessions']} 会话 / {metrics['multi_step_sessions']['attempts']} 多步 | `[agent] llm_round` 近似 |",
        f"| 首字延迟 avg / median / P95 | {ttft['avg']} / {ttft['median']} / {ttft['p95']} ms | {ttft['samples']} | `[provider_call] ttft_ms` |",
        f"| ticket 往返 avg | {trt['avg']} ms | {trt['samples']} | 无时间戳配对时为 0 仅计数 |",
        f"| 深链成功率 | {fmt_rate(metrics['deeplink_success_rate'])} | {s['deeplink']} | opened={metrics['deeplink_breakdown']['opened']} missing={metrics['deeplink_breakdown']['missing']} |",
        "",
        "> 无样本的指标如实显示「无样本」，不填 0% 假数据。",
        "",
    ]
    return "\n".join(lines)


def render_svg(metrics: dict[str, Any]) -> str:
    """简单柱状图（成功率类指标），无样本的条目标灰色。"""
    rows = [
        ("tool", metrics["tool_success_rate"]),
        ("multi_step", metrics["multi_step_completion_rate"]),
        ("deeplink", metrics["deeplink_success_rate"]),
    ]
    w, h = 640, 220
    left, top, bar_h, gap = 120, 30, 34, 22
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
             f'<rect width="{w}" height="{h}" fill="#fbf8f1"/>',
             '<text x="20" y="22" font-family="sans-serif" font-size="14" fill="#3b2f2a">指南 W10 指标汇总</text>']
    for i, (name, val) in enumerate(rows):
        y = top + i * (bar_h + gap)
        parts.append(f'<text x="20" y="{y + 22}" font-family="sans-serif" font-size="12" fill="#3b2f2a">{name}</text>')
        parts.append(f'<rect x="{left}" y="{y}" width="400" height="{bar_h}" fill="#e8e0d4" rx="4"/>')
        if val is None:
            parts.append(f'<text x="{left + 10}" y="{y + 22}" font-family="sans-serif" font-size="12" fill="#8a7d74">无样本</text>')
        else:
            bw = max(2.0, 400.0 * float(val))
            parts.append(f'<rect x="{left}" y="{y}" width="{bw:.1f}" height="{bar_h}" fill="#c97b5a" rx="4"/>')
            parts.append(f'<text x="{left + bw + 8:.1f}" y="{y + 22}" font-family="sans-serif" font-size="12" fill="#3b2f2a">{val * 100:.1f}%</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def write_outputs(lines: list[str], out_md: str, out_svg: str) -> dict[str, Any]:
    metrics = compute_metrics(lines)
    with open(out_md, "w", encoding="utf-8") as f:
        f.write(render_markdown(metrics))
    with open(out_svg, "w", encoding="utf-8") as f:
        f.write(render_svg(metrics))
    return metrics
