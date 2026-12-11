"""wechat_direct 跨模块鸭子类型契约固化测试。

被测对象：``wechat_direct`` 包出口契约 + ``WeChatConnector`` 类级反射成员。

锁定来源：``utils/humanize_delivery.py`` 通过 ``getattr(connector, 名称, None)``
反射以下成员（缺失不报错、只静默退化）：

- ``:30`` ``getattr(connector, "humanize_scope", None)``
- ``:54`` ``getattr(connector, "send_reply_segments", None)``
- ``:65`` ``getattr(connector, "_peer_lock", None)``
- ``:66`` ``getattr(connector, "_session_key", None)``

这四者构成跨模块鸭子类型契约：删掉或改名不会抛异常，只会悄悄丢掉逐 peer
串行化与作用域解析（AGENTS.md §3 多用户隔离红线）。本测试把这些隐式契约
钉成可执行断言，防止本次重构把"删了也不报错"的东西删掉。

约束：只读、无网络、无凭证、无状态残留；不实例化 ``WeChatConnector``
（构造需要微信凭证 / 网络），只做类级反射。
"""

from __future__ import annotations

import inspect

import pytest

import wechat_direct
from wechat_direct import wechat_connector as wc

# ---------------------------------------------------------------------------
# 1. 包出口契约
# 契约来源：wechat_direct/__init__.py:1-3
# ---------------------------------------------------------------------------


def test_package_exports_exact_all_list():
    """``import wechat_direct`` 后 ``__all__`` 必须是这三个出口，顺序固定。"""
    assert wechat_direct.__all__ == [
        "WeChatConnector",
        "get_connector",
        "get_wechat_state",
    ], (
        "包出口 __all__ 被改动；契约来源 wechat_direct/__init__.py:3。"
        "humanize_delivery.py:61-64 与 speaker/speaker.py:68 均按这些名字导入。"
    )


def test_package_exports_accessible_and_identity_matches():
    """三个出口必须可访问，且与 wechat_connector 内的真源同一对象。"""
    for name in ("WeChatConnector", "get_connector", "get_wechat_state"):
        exported = getattr(wechat_direct, name, None)
        assert exported is not None, f"包出口 `{name}` 不可访问（契约 __init__.py:3）"

    assert callable(wechat_direct.WeChatConnector)
    assert callable(wechat_direct.get_connector)
    assert callable(wechat_direct.get_wechat_state)

    assert wechat_direct.WeChatConnector is wc.WeChatConnector
    assert wechat_direct.get_connector is wc.get_connector
    assert wechat_direct.get_wechat_state is wc.get_wechat_state


# ---------------------------------------------------------------------------
# 2. getattr 鸭子类型契约（类级反射，禁止实例化）
# 契约来源：utils/humanize_delivery.py:30 / :54 / :65 / :66
# ---------------------------------------------------------------------------

# 成员名 -> (依赖方行号, 依赖说明)
_DUCK_CONTRACTS: dict[str, tuple[str, str]] = {
    "humanize_scope": (
        "utils/humanize_delivery.py:30",
        "_scope_from() 用它把 peer 解析为 (user_key, character_id)；"
        "缺失则拟人度配置退化为全局读取，丢掉逐用户 / 逐角色作用域",
    ),
    "send_reply_segments": (
        "utils/humanize_delivery.py:54",
        "segment_sender() 用它作为分段发送口；"
        "缺失则主动消息不做分段投递（send_proactive_segmented_result 返回 None）",
    ),
    "_peer_lock": (
        "utils/humanize_delivery.py:65",
        "逐 peer 串行化锁；缺失则并发出站不再按 peer 互斥，"
        "可能跨用户串扰（AGENTS.md §3 多用户隔离红线）",
    ),
    "_session_key": (
        "utils/humanize_delivery.py:66",
        "peer → session key 解析；缺失则锁无法按 peer 隔离，"
        "作用域解析一并失效",
    ),
}


@pytest.mark.parametrize(
    "member, source, note",
    [
        pytest.param(name, src, note, id=name)
        for name, (src, note) in _DUCK_CONTRACTS.items()
    ],
)
def test_connector_class_exposes_duck_member(member: str, source: str, note: str):
    """``WeChatConnector`` 类上必须存在该成员，且为可调用方法。

    用 ``hasattr`` + ``inspect.getattr_static`` 做类级反射；
    不实例化、不触发属性 getter、不读外部状态。
    """
    cls = wc.WeChatConnector

    assert hasattr(cls, member), (
        f"WeChatConnector 缺少成员 `{member}`；依赖方 {source} —— {note}。"
        "该成员被 getattr 反射，缺失不会报错只会静默退化，重构不得删除 / 改名。"
    )

    static_value = inspect.getattr_static(cls, member)
    assert static_value is not None, (
        f"WeChatConnector.`{member}` 经 inspect.getattr_static 取不到；"
        f"依赖方 {source} —— {note}"
    )
    assert callable(static_value), (
        f"WeChatConnector.`{member}` 存在但不可调用；"
        f"依赖方 {source} 以 callable 判断后调用 —— {note}"
    )


# ---------------------------------------------------------------------------
# 3. split_reply_for_wechat 行为契约
# 契约来源：wechat_connector.py:436-468；对外口 speaker/speaker.py:68、
# humanize_delivery.py:63。纯函数式文本拆条，可安全直接调用。
# ---------------------------------------------------------------------------


def test_split_short_text_returns_nonempty_semantic_preserving_segments():
    """普通短文本：返回 list[str]，非空，拼回后语义不丢。"""
    text = "你好，今天过得怎么样？"

    segments = wc.split_reply_for_wechat(text)

    assert isinstance(segments, list), "拆条结果必须为 list[str]"
    assert len(segments) >= 1, "短文本至少返回一段"
    assert all(isinstance(seg, str) and seg for seg in segments), "每段必须为非空 str"
    # 拼回语义不丢：去换行后与原文逐字符一致（拆条只切分，不删字）
    assert "".join(segments).replace("\n", "") == text.replace("\n", "")


def test_split_overlong_text_respects_hard_limit():
    """超长文本：返回 list[str]，每段长度不超过拆条实现的上限。

    上限取自代码实况 ``wc._SPLIT_MAX_CHARS``，不写死魔数；
    ``hard_limit`` 口径与生产调用一致（``humanize_delivery.py:75``
    传 ``_speaker_reply_hard_limit()``，对应 speaker_reply_enabled 开关）。
    """
    cap = wc._SPLIT_MAX_CHARS
    hard_limit = wc._speaker_reply_hard_limit()
    long_text = "字" * (cap * 3)

    segments = wc.split_reply_for_wechat(long_text, hard_limit=hard_limit)

    assert isinstance(segments, list), "拆条结果必须为 list[str]"
    assert len(segments) >= 1, "超长文本至少返回一段"
    assert all(isinstance(seg, str) and seg for seg in segments), "每段必须为非空 str"
    for seg in segments:
        assert len(seg) <= cap, (
            f"拆条超长：单段 {len(seg)} 字 > 上限 {cap} 字"
            "（_SPLIT_MAX_CHARS，wechat_connector.py:388）"
        )


# ---------------------------------------------------------------------------
# 4. voice_send_blocked / token_window_state 烟测
# 契约来源：wechat_connector.py:305-352（token_window_state）、
# :355-387（voice_send_blocked）。
#
# 两个函数对"状态文件缺失"均有回退分支：读不到文件时返回默认 dict / 放行，
# 不要求外部状态文件就位，因此直接用合成 owner 调用即可；读取路径不写盘，
# 无需 tmp_path，也不会留下状态残留。
# ---------------------------------------------------------------------------

_SMOKE_OWNER = "99900012345"


def test_token_window_state_smoke_no_exception_returns_dict():
    """token_window_state 不抛异常，返回可判真假的 dict 且含 state 字段。"""
    state = wc.token_window_state(_SMOKE_OWNER, 0)

    assert isinstance(state, dict), "token_window_state 必须返回 dict"
    assert "state" in state, "返回 dict 必须含 state 字段"
    assert isinstance(state["state"], str), "state 必须为可判真假的字符串"
    # 缺失文件时回退口径：state 为 "missing"（wechat_connector.py:323-325）
    assert state["state"] in {"missing", "empty", "dead", "dying", "fresh", "error"}


def test_voice_send_blocked_smoke_returns_bool():
    """voice_send_blocked 不抛异常，返回可判真假的 bool。"""
    # owner 为 None：直接放行（wechat_connector.py:362-363）
    assert wc.voice_send_blocked(None) is False

    blocked = wc.voice_send_blocked(_SMOKE_OWNER, 0)
    assert isinstance(blocked, bool), "voice_send_blocked 必须返回 bool"
