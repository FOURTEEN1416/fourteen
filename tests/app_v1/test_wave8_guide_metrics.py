"""指南 W10 指标口径单测。"""

from __future__ import annotations

from observability.guide_metrics import compute_metrics, render_markdown, render_svg


def test_no_samples_are_not_faked() -> None:
    m = compute_metrics([])
    assert m["tool_success_rate"] is None
    assert m["multi_step_completion_rate"] is None
    assert m["deeplink_success_rate"] is None
    assert m["first_token_latency_ms"]["samples"] == 0
    md = render_markdown(m)
    assert "无样本" in md
    assert "<svg" in render_svg(m)


def test_metrics_from_sample_logs() -> None:
    lines = [
        '{"event":"[tool_gate] 终审调度工具 session=a tools=[weather] any_ok=True","logger":"orchestrator.optimized"}',
        '{"event":"[tool_gate] 终审调度工具 session=b tools=[search] any_ok=False","logger":"orchestrator.optimized"}',
        '{"event":"[agent] llm_round session=s1 round=1 tool_calls=[weather] content_len=0","logger":"orchestrator.optimized"}',
        '{"event":"[agent] llm_round session=s1 round=2 tool_calls=[] content_len=12","logger":"orchestrator.optimized"}',
        '{"event":"[provider_call] provider=agnes model=x stream=True ok=True elapsed_ms=3000 ttft_ms=2100","logger":"llm_provider.openai_compatible"}',
        '{"event":"[provider_call] provider=agnes model=x stream=True ok=True elapsed_ms=1000 ttft_ms=900","logger":"llm_provider.openai_compatible"}',
        '{"event":"integration.ticket.issued ticket=t1"}',
        '{"event":"integration.result.recorded ticket=t1"}',
        '{"event":"integration.deeplink.opened"}',
        '{"event":"integration.deeplink.missing"}',
    ]
    m = compute_metrics(lines)
    assert m["tool_success_rate"] == 0.5
    assert m["multi_step_completion_rate"] == 1.0
    assert m["first_token_latency_ms"]["samples"] == 2
    assert m["first_token_latency_ms"]["median"] == 1500.0
    assert m["ticket_roundtrip_ms"]["samples"] == 1
    assert m["deeplink_success_rate"] == 0.5
