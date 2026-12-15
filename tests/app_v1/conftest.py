"""tests/app_v1 公共夹具（冻结）。

三条纪律：
1. 测试必须显式 dev 环境（JWT_SECRET 必填）。
2. 每个用例用独立 sqlite 文件，禁止碰 data/ 真实库。
3. 不联网、不连真实 LLM。
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("AI_GF_ENV", "dev")
os.environ.setdefault("JWT_SECRET", "test-secret-key-for-pytest-only-0123456789abcdef")
os.environ.setdefault("API_KEY_ENABLED", "false")
# 认证流用例需要真实 users 表；指向独立测试库，绝不碰开发库。
os.environ.setdefault(
    "APP_DATABASE_URL",
    "sqlite+aiosqlite:///" + str(os.environ.get("AGF_TEST_DB", "") or "D:/Desktop/ai-girlfriend/data/app_v1_test.db"),
)


@pytest.fixture(autouse=True)
def isolated_stores(tmp_path, monkeypatch):
    monkeypatch.setenv("AGF_WORLD_DB", str(tmp_path / "world.sqlite3"))
    monkeypatch.setenv("AGF_GROUP_DB", str(tmp_path / "group.sqlite3"))
    monkeypatch.setenv("AGF_APP_V1_DB", str(tmp_path / "app_v1.sqlite3"))
    yield


@pytest.fixture
def uid() -> int:
    return 1


class FakeLLM:
    """确定性假模型：按脚本回放，记录被调用时的 system_prompt。"""

    def __init__(self, replies: list[str] | None = None) -> None:
        self.replies = list(replies or ["嗯。"])
        self.calls: list[dict] = []

    async def chat(self, *args, **kwargs):
        self.calls.append(kwargs)
        if not self.replies:
            return "…"
        return self.replies.pop(0)

    async def chat_stream(self, *args, **kwargs):
        for ch in await self.chat(*args, **kwargs):
            yield ch


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()
