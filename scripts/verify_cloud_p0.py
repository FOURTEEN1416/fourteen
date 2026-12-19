"""真实云端验收：在 AGF_CLOUD_BASE 指向的服务器上复现并验证四个 P0 修复。

只读/写测试账号，不动其他用户数据。输出每项 PASS/FAIL 与原始片段。
"""

from __future__ import annotations

import json
import os
import sys
import uuid

import httpx

BASE = os.environ.get("AGF_CLOUD_BASE", "http://127.0.0.1:8000")
V1 = f"{BASE}/api/app/v1"
# 每次运行随机密码：仓库是公开的，不允许把可用凭据写进脚本。
_ACCOUNT_PASS = f"Acc!{uuid.uuid4().hex[:14]}"


def register(c: httpx.Client, tag: str) -> str:
    r = c.post(
        f"{BASE}/api/auth/register",
        json={
            "email": f"{tag}@example.com",
            "username": tag,
            "password": _ACCOUNT_PASS,
            "display_name": tag,
        },
    )
    r.raise_for_status()
    token = r.json()["access_token"]
    c.headers["Authorization"] = f"Bearer {token}"
    return token


def consent(c: httpx.Client) -> None:
    boot = c.get(f"{V1}/bootstrap")
    ver = boot.json().get("agreement_version") or "1.0"
    c.post(f"{V1}/me/consent", json={"agreement_version": ver})


def sse(c: httpx.Client, cid: str, text: str, client_id: str, session_id: str = "") -> dict:
    """跑一次单聊 SSE，返回 {'events': [...], 'session_id': ..., 'bubbles': [...], 'text': ...}"""
    out = {"events": [], "session_id": session_id, "bubbles": [], "text": ""}
    with c.stream(
        "POST",
        f"{V1}/chat/{cid}/stream",
        json={
            "client_msg_id": client_id,
            "text": text,
            "message_type": "text",
            "session_id": session_id,
            "reply_to": "",
        },
        timeout=120.0,
    ) as resp:
        for line in resp.iter_lines():
            if not line or not line.startswith("data: "):
                continue
            payload = line[6:]
            if payload.strip() == "[DONE]":
                break
            try:
                ev = json.loads(payload)
            except json.JSONDecodeError:
                continue
            out["events"].append(ev.get("type"))
            if ev.get("type") == "ack":
                out["session_id"] = ev.get("session_id") or out["session_id"]
            if ev.get("type") == "bubble":
                out["bubbles"].append(ev.get("text"))
            if ev.get("type") == "error":
                out["error"] = ev
            if ev.get("type") == "done":
                out["text"] = ev.get("text") or ""
                out["session_id"] = ev.get("session_id") or out["session_id"]
                out["bubbles"] = ev.get("bubbles") or out["bubbles"]
    return out


def main() -> int:
    results: list[tuple[str, bool, str]] = []
    tag = f"acc_{uuid.uuid4().hex[:8]}"

    with httpx.Client(timeout=120.0) as c:
        register(c, tag)
        consent(c)

        # ── P0-4 朋友圈：新用户第一次请求（1.2.0 会 500）──
        r = c.get(f"{V1}/moments?cid=default&limit=6")
        ok = r.status_code == 200 and len(r.json().get("items", [])) == 6
        results.append(("P0-4 朋友圈首次请求 200 且 6 条", ok, f"{r.status_code} {r.text[:200]}"))

        # ── P0-3 自我介绍：无微信绑定也能存 ──
        r = c.put(f"{V1}/me/profile", json={"self_intro": "我是阿澈，做产品，夜里写东西", "city": "昆明"})
        ok = r.status_code == 200 and "阿澈" in r.text
        results.append(("P0-3 账号级画像可写（无需微信绑定）", ok, f"{r.status_code} {r.text[:200]}"))

        # ── bootstrap：threads + profile ──
        r = c.get(f"{V1}/bootstrap")
        body = r.json() if r.status_code == 200 else {}
        threads = body.get("threads") or []
        ok = r.status_code == 200 and len(threads) > 0 and body.get("profile_filled") is True
        results.append(
            ("bootstrap 下发 threads[] 与 profile", ok, f"threads={len(threads)} profile_filled={body.get('profile_filled')}")
        )

        # ── P0-1 会话连续性：两轮埋暗号 ──
        cid = body.get("active_character_id") or "default"
        first = sse(c, cid, "记住一个暗号 蓝莓七号 别忘", f"c_{uuid.uuid4().hex[:8]}")
        sid1 = first["session_id"]
        second = sse(c, cid, "刚才的暗号是什么", f"c_{uuid.uuid4().hex[:8]}", session_id=sid1)
        joined = "".join(second.get("bubbles") or [])
        ok = "蓝莓七号" in joined
        results.append(
            (
                "P0-1 第二轮仍记得「蓝莓七号」",
                ok,
                f"sid={sid1[:24]} reply={joined[:120]!r}",
            )
        )

        # ── P0-7 风格：0 标点 + ≤2 条 ──
        punct = "。，！？；：、"
        no_punct = not any(p in joined for p in punct)
        few = 1 <= len(second.get("bubbles") or []) <= 2
        results.append(
            (
                "P0-7 回复 0 标点且 ≤2 条气泡",
                no_punct and few,
                f"bubbles={second.get('bubbles')}",
            )
        )

        # ── 撤回链路（自己发的消息）──
        r = c.get(f"{V1}/chat/{cid}/thread?limit=5")
        msgs = r.json().get("messages", []) if r.status_code == 200 else []
        mine = [m for m in msgs if m["sender"]["kind"] == "user"]
        ok = False
        detail = "no user message"
        if mine:
            mid = mine[-1]["message_id"]
            rr = c.post(f"{V1}/chat/{cid}/messages/{mid}/recall", json={})
            ok = rr.status_code == 200
            after = c.get(f"{V1}/chat/{cid}/thread?limit=5").json()
            tomb = [m for m in after["messages"] if m["message_id"] == mid]
            ok = ok and bool(tomb) and int(tomb[0].get("recalled_at") or 0) > 0
            detail = f"recall={rr.status_code} tombstone_ts={tomb[0].get('recalled_at') if tomb else None}"
        results.append(("P0-5 撤回留下墓碑（不物理删除）", ok, detail))

        # ── 角色删除端点：内置角色拒绝、错误信封可读 ──
        # 注意不能拿 active_character_id 当内置角色：新注册账号的当前角色是自动创建的
        # 初始角色（可删）；这里要钉死的是内置 default 拒绝删除。
        rd = c.delete(f"{V1}/characters/default")
        ok = rd.status_code == 422 and rd.json().get("error_code") == "APP_INVALID_INPUT"
        results.append(
            (
                "角色删除端点存在且拒绝删内置角色",
                ok,
                f"{rd.status_code} {rd.text[:140]}",
            )
        )

    print("\n=== 真实云端验收 ===")
    bad = 0
    for name, ok, detail in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}\n       {detail}")
        if not ok:
            bad += 1
    print(f"\n合计 {len(results)} 项，失败 {bad} 项")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
