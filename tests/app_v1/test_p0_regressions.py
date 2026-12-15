"""P0 回归测试：这一轮修的四个「真实云端复现过」的缺陷。

对应 docs/app/2026-12-15-逐项诊断与原子拆解.md：

* P0-1 单聊每轮新建 session → 失忆
* P0-3 自我介绍要求微信绑定 / 跨门户键不一致
* P0-4 朋友圈种子主键冲突 → 第二个用户 500
* P0-7 风格只靠 prompt → 长段落、带标点、刷屏

这些用例不联网、不连真实 LLM，全部可离线跑。
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX

# ── P0-7 语言风格：确定性后处理 ───────────────────────


def test_de_punctuate_strips_all_punctuation() -> None:
    from api.app_v1 import style

    raw = "行，记下了。哼，搞得跟什么秘密情报一样！蓝莓七号……下次见面要是说错，看我怎么收拾你？"
    out = style.de_punctuate(raw)
    for ch in style.PUNCT:
        assert ch not in out
    assert "…" not in out
    # 语义保留：关键字都在
    assert "蓝莓七号" in out
    assert "收拾你" in out


def test_plan_bubbles_caps_count_and_length_single_chat() -> None:
    from api.app_v1 import style

    raw = (
        "今天买到很甜的番茄。回来的路上一直在想晚饭怎么炒，"
        "结果走到楼下才发现忘了买葱。算了，明天再说吧。"
    )
    bubbles = style.plan_bubbles(raw)
    assert 1 <= len(bubbles) <= 2, bubbles
    assert all(len(b) <= 30 for b in bubbles), bubbles
    assert all("。" not in b and "，" not in b for b in bubbles)


def test_plan_bubbles_multi_chat_single_sentence() -> None:
    from api.app_v1 import style

    raw = "你们俩先聊。我去把水烧上，等下回来。"
    bubbles = style.plan_bubbles(raw, multi=True)
    assert len(bubbles) == 1, bubbles
    assert len(bubbles[0]) <= 45


def test_strip_meta_talk() -> None:
    from api.app_v1 import style

    raw = "作为 AI 我不能透露这些。行吧，那我告诉你。"
    out = style.de_punctuate(raw)
    assert "作为" not in out
    assert "AI" not in out
    assert "告诉你" in out


def test_repetition_detection() -> None:
    from api.app_v1 import style

    assert style.looks_repetitive("行 记下了", ["行 记下了 别催"])
    assert not style.looks_repetitive("今天风好大", ["行 记下了"])


# ── P0-1 会话连续性 ──────────────────────────────────


def test_thread_session_is_stable_across_calls() -> None:
    """同一个 (user, direct, cid) 两次取必须拿到同一个 session。"""
    from api.app_v1 import deps, threads

    uid = 9001
    first = deps.ensure_session(uid, "", "shisi")
    second = deps.ensure_session(uid, "", "shisi")
    assert first == second
    assert threads.get_session(uid, "direct", "shisi") == first

    # 不同角色各自独立
    other = deps.ensure_session(uid, "", "alan")
    assert other != first

    # 别人拿不到同一个（按 user 隔离）
    other_user = deps.ensure_session(9002, "", "shisi")
    assert other_user != first


def test_thread_session_respects_explicit_and_rejects_foreign() -> None:
    from api.app_v1 import deps
    from api.app_v1.contracts import AppError

    uid = 9101
    sid = deps.ensure_session(uid, "", "shisi")
    # 显式传入自己的 session → 原样复用
    assert deps.ensure_session(uid, sid, "shisi") == sid
    # 传别人的 session → 4xx 语义，不静默新建
    with pytest.raises(AppError):
        deps.ensure_session(uid, "999999:app:deadbeef", "shisi")


def test_thread_reset_creates_new_session() -> None:
    from api.app_v1 import deps, threads

    uid = 9201
    old = deps.ensure_session(uid, "", "shisi")
    new = threads.reset(uid, "direct", "shisi")
    assert new != old
    assert deps.ensure_session(uid, "", "shisi") == new


# ── P0-4 朋友圈：两个用户不再冲突 ─────────────────────


async def _client() -> httpx.AsyncClient:
    from api.database import init_db

    await init_db()
    app = create_api_app()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient, tag: str) -> dict[str, str]:
    from api.consent import CURRENT_AGREEMENT_VERSION

    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"{tag}@example.com",
            "username": tag,
            "password": "Passw0rd!123",
            "display_name": tag,
        },
    )
    assert reg.status_code == 200, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    # 写路径要求「已同意协议」（deps.require_consent），这里按真实流程先记一次
    consent = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert consent.status_code == 200, consent.text
    return headers


def test_two_users_see_same_character_moments_without_500() -> None:
    """1.2.0 的真实故障：第二个用户 GET /moments 直接 500（种子主键冲突）。"""

    async def _run() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h1 = await _register(c, f"m1_{tag}")
            h2 = await _register(c, f"m2_{tag}")

            r1 = await c.get(f"{API_PREFIX}/moments?cid=default", headers=h1)
            assert r1.status_code == 200, r1.text
            assert len(r1.json()["items"]) == 6

            r2 = await c.get(f"{API_PREFIX}/moments?cid=default", headers=h2)
            assert r2.status_code == 200, r2.text
            assert len(r2.json()["items"]) == 6
            # 两个用户看到的是各自的副本，id 不串
            ids1 = {i["id"] for i in r1.json()["items"]}
            ids2 = {i["id"] for i in r2.json()["items"]}
            assert ids1.isdisjoint(ids2)

            # 再请求一次仍然幂等（不会变成 12 条）
            again = await c.get(f"{API_PREFIX}/moments?cid=default", headers=h1)
            assert len(again.json()["items"]) == 6

    asyncio.run(_run())


def test_moment_publish_like_comment_roundtrip() -> None:
    async def _run() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h = await _register(c, f"mp_{tag}")
            await c.get(f"{API_PREFIX}/moments?cid=default", headers=h)

            created = await c.post(
                f"{API_PREFIX}/moments",
                headers=h,
                json={"text": "今天想早点睡", "image_key": "life-desk"},
            )
            assert created.status_code == 200, created.text
            moment = created.json()
            assert moment["author_kind"] == "user"
            mid = moment["id"]

            listed = await c.get(f"{API_PREFIX}/moments?cid=default", headers=h)
            ids = [i["id"] for i in listed.json()["items"]]
            assert mid in ids

            liked = await c.post(f"{API_PREFIX}/moments/{mid}/like", headers=h, json={"on": True})
            assert liked.status_code == 200 and liked.json()["likes"] == 1

            comment = await c.post(
                f"{API_PREFIX}/moments/{mid}/comments",
                headers=h,
                json={"text": "早点睡"},
            )
            assert comment.status_code == 200, comment.text
            comments = await c.get(f"{API_PREFIX}/moments/{mid}/comments", headers=h)
            assert [x["text"] for x in comments.json()["items"]] == ["早点睡"]

            # 真人脸配图必须被拒
            bad = await c.post(
                f"{API_PREFIX}/moments",
                headers=h,
                json={"text": "x", "image_key": "portrait"},
            )
            assert bad.status_code == 422, bad.text

    asyncio.run(_run())


# ── P0-3 自我介绍：不依赖微信绑定 ─────────────────────


def test_profile_save_without_wechat_binding() -> None:
    """1.2.0 的 PUT /api/user/self-profile 没绑微信直接 409。"""

    async def _run() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h = await _register(c, f"pf_{tag}")

            empty = await c.get(f"{API_PREFIX}/me/profile", headers=h)
            assert empty.status_code == 200, empty.text
            assert empty.json()["empty"] is True

            saved = await c.put(
                f"{API_PREFIX}/me/profile",
                headers=h,
                json={"self_intro": "我是阿澈，做产品，夜里写东西", "city": "昆明"},
            )
            assert saved.status_code == 200, saved.text
            assert saved.json()["profile"]["self_intro"] == "我是阿澈，做产品，夜里写东西"

            # bootstrap 也要带上画像 + threads（App 冷启动一次拉齐）
            boot = await c.get(f"{API_PREFIX}/bootstrap", headers=h)
            assert boot.status_code == 200, boot.text
            body = boot.json()
            assert body["profile_filled"] is True
            assert body["profile"]["self_intro"].startswith("我是阿澈")
            assert isinstance(body["threads"], list)

    asyncio.run(_run())


def test_profile_partial_update_keeps_other_fields() -> None:
    async def _run() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            h = await _register(c, f"pf2_{tag}")
            await c.put(f"{API_PREFIX}/me/profile", headers=h, json={"self_intro": "a", "city": "昆明"})
            second = await c.put(f"{API_PREFIX}/me/profile", headers=h, json={"nickname": "阿澈"})
            body = second.json()["profile"]
            assert body["self_intro"] == "a"
            assert body["city"] == "昆明"
            assert body["nickname"] == "阿澈"

    asyncio.run(_run())


# ── 撤回 / 引用：链路必须真的通 ──────────────────────


def test_recall_marks_tombstone_not_delete() -> None:
    from api.app_v1 import threads

    uid = 9301
    threads.put_meta(uid, "42", client_msg_id="c_abc", thread="chat:shisi")
    assert threads.recall(uid, "42", by="user") is True
    meta = threads.meta_of(uid, ["42"]).get("42")
    assert meta is not None and int(meta["recalled_at"]) > 0
    assert meta["recalled_by"] == "user"
    # 幂等：重复撤回不报错、时间戳不被改写
    first_at = int(meta["recalled_at"])
    threads.recall(uid, "42", by="user")
    assert int(threads.meta_of(uid, ["42"])["42"]["recalled_at"]) == first_at


# ── 角色删除：内置不可删、线程绑定要一起清 ───────────────


def test_delete_builtin_character_is_refused() -> None:
    """内置角色是产品底座，App 侧删除必须被明确拒绝而不是 500。"""

    async def _run() -> None:
        async with await _client() as c:
            tag = uuid.uuid4().hex[:8]
            headers = await _register(c, f"del_{tag}")
            resp = await c.delete(f"{API_PREFIX}/characters/default", headers=headers)
            assert resp.status_code == 422, resp.text
            body = resp.json()
            assert body["error_code"] == "APP_INVALID_INPUT"

    asyncio.run(_run())


def test_thread_purge_clears_binding_and_meta() -> None:
    from api.app_v1 import threads

    uid = 9302
    sid = threads.get_or_create(uid, "direct", "tmp_char_x")
    assert sid
    threads.put_meta(uid, "77", client_msg_id="c_x", thread="chat:tmp_char_x")
    receipt = threads.purge(uid, "direct", "tmp_char_x")
    assert receipt["threads"] == 1
    assert threads.get_session(uid, "direct", "tmp_char_x") == ""
    assert threads.meta_of(uid, ["77"]).get("77") is None
