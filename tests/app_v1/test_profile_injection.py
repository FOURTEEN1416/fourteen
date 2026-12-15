"""「我的自我介绍」必须真的进对话上下文（P0-9 的回归测试）。

1.2.0 的病：页面能填、库里有，但 prompt 里没有，角色照样问「你是谁」。
这条测试盯死三件事：
  1. 账号级画像能写进 `app_user_profile`（profile.put）；
  2. `context.realtime_context.build_realtime_block()` 一定带出画像段落；
  3. 单聊是真的把 `user_id` 一路传到建 prompt 的地方（改坏了会立刻红）。
"""

from __future__ import annotations

import inspect
import re

import pytest

from api.app_v1 import profile
from context import realtime_context


@pytest.fixture()
def profile_user(tmp_path, monkeypatch):
    """独立的临时库，避免动到开发库里的画像。"""
    monkeypatch.setenv("AGF_APP_DB", str(tmp_path / "profile.sqlite3"))
    yield 42


def test_prompt_block_carries_self_intro(profile_user: int) -> None:
    uid = profile_user
    profile.put(
        uid,
        {
            "self_intro": "我是阿澈，在昆明做产品",
            "nickname": "阿澈",
            "city": "昆明",
            "important_people": "总失联的老同学老周",
        },
    )

    block = profile.prompt_block(uid)
    assert "用户画像" in block
    assert "阿澈" in block
    assert "老周" in block
    # 画像块必须自带防编造约束（这条是产品语义，不是可选修饰）
    assert "不得编造" in block


def test_realtime_block_includes_profile(profile_user: int) -> None:
    uid = profile_user
    profile.put(uid, {"self_intro": "我是阿澈，夜里写东西", "city": "昆明"})

    block = realtime_context.build_realtime_block(user_id=uid, character_id="default")
    assert "用户画像" in block
    assert "夜里写东西" in block
    # 时间块与画像块共存，不是二选一
    assert "现在" in block or "时间" in block


def test_empty_profile_yields_no_block(profile_user: int) -> None:
    uid = profile_user
    profile.put(uid, {})
    assert profile.prompt_block(uid) == ""


def test_chat_route_passes_user_id_into_prompt_builder() -> None:
    """静态守护：单聊把 user_id 传进 process_message_stream，否则画像注定注入不了。

    这不是形式主义——1.2.0 正是断在这一跳上（BFF 不知道 user_id，
    内核也就无从读账号级画像）。
    """
    src = inspect.getsource(__import__("api.app_v1.routes_chat", fromlist=["x"]))
    call = re.search(r"process_message_stream\((?:[^()]|\([^()]*\))*\)", src, re.S)
    assert call is not None, "routes_chat 里没找到 process_message_stream 调用"
    assert "user_id=user_id" in call.group(0), "单聊没有把 user_id 传给内核，画像无法注入"


def test_prompt_builder_calls_realtime_block() -> None:
    """静态守护：建 system prompt 的地方必须调用 build_realtime_block。"""
    src = inspect.getsource(
        __import__("orchestrator.optimized_orchestrator", fromlist=["x"])
    )
    assert "build_realtime_block(" in src
    assert "user_id=user_id" in src
