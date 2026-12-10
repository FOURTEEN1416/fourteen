"""2026-12-10 供应商欠费长熔断回归测试。

生产 `nex` 因 HTTP 402 insufficient_credits 连续失败 103 次：每轮都先打一发
必失败请求再降级，白白增加时延。额度类错误必须直接长熔断，而不是按抖动重试。
"""

from __future__ import annotations

import asyncio
import time

from llm_provider.multi_provider_gateway import MultiProviderGateway


class _BillingBrokenProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def chat(self, **kwargs):
        self.calls += 1
        raise RuntimeError("HTTP 402: insufficient_credits")


class _HealthyProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def chat(self, **kwargs):
        self.calls += 1
        return "正常回复"


def _gateway(primary, backup) -> MultiProviderGateway:
    gw = MultiProviderGateway(inherit_platform=False)
    gw._providers = {"nex": primary, "zhipu": backup}
    gw._chain = ["nex", "zhipu"]
    gw._current_index = 0
    return gw


def test_billing_error_opens_long_breaker_and_skips_next_round():
    primary, backup = _BillingBrokenProvider(), _HealthyProvider()
    gw = _gateway(primary, backup)

    first = asyncio.run(gw.chat("在吗"))
    second = asyncio.run(gw.chat("在吗"))

    assert first == second == "正常回复"
    assert primary.calls == 1  # 第二轮直接跳过欠费供应商
    assert backup.calls == 2
    assert gw._breaker_open("nex") is True
    assert gw._breaker_open_until["nex"] - time.time() > 3000


def test_non_billing_error_still_uses_normal_breaker():
    class _Flaky:
        def __init__(self) -> None:
            self.calls = 0

        async def chat(self, **kwargs):
            self.calls += 1
            raise RuntimeError("HTTP 500 upstream error")

    flaky, backup = _Flaky(), _HealthyProvider()
    gw = _gateway(flaky, backup)

    asyncio.run(gw.chat("hi"))
    asyncio.run(gw.chat("hi"))

    # 普通错误阈值 2：前两次都会探测（不是欠费长熔断）
    assert flaky.calls == 2
    assert gw._breaker_open("nex") is True
    assert gw._breaker_open_until["nex"] - time.time() < 300
