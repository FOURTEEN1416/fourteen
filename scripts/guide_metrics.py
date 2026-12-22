"""指南 W10 指标脚本：读日志 → 输出 Markdown + SVG 汇总。

用法：
    python scripts/guide_metrics.py --log /var/log/ai-girlfriend.log \
        --out-md docs/app/2026-12-22-指南W10-指标汇总.md \
        --out-svg docs/app/2026-12-22-指南W10-指标汇总.svg
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from observability.guide_metrics import compute_metrics, write_outputs  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="指南 W10 指标汇总")
    parser.add_argument("--log", default="", help="日志文件（JSONL 或文本行）；为空则用内置样本")
    parser.add_argument("--out-md", default="docs/app/2026-12-22-指南W10-指标汇总.md")
    parser.add_argument("--out-svg", default="docs/app/2026-12-22-指南W10-指标汇总.svg")
    args = parser.parse_args()

    if args.log:
        lines = Path(args.log).read_text(encoding="utf-8", errors="ignore").splitlines()
    else:
        lines = [
            '{"event":"[tool_gate] 终审调度工具 session=a tools=[weather] any_ok=True","logger":"orchestrator.optimized"}',
            '{"event":"[tool_gate] 终审调度工具 session=b tools=[search] any_ok=False","logger":"orchestrator.optimized"}',
            '{"event":"[provider_call] provider=agnes model=x stream=True ok=True elapsed_ms=3000 ttft_ms=2100","logger":"llm_provider.openai_compatible"}',
        ]
    metrics = write_outputs(lines, args.out_md, args.out_svg)
    print(f"wrote {args.out_md} / {args.out_svg}")
    print(metrics)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
