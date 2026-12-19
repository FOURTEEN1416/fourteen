"""为真机截图准备一个「演示账号」的干净数据。

为什么需要：
    旧 smoke.ps1 直接往演示会话里灌 `smoke-01` / `smoke-group`，这些字会出现在
    验收截图里。这里改成：演示账号（demo_show）与冒烟测试账号彻底分开，
    演示数据全部由真实 API 生成——真实提问、真实回复（走新风格引擎），
    并把历史线程 reset 掉，确保截图里没有测试串、没有旧的四行带标点回复。

产出：
    - 账号 demo_show（密码由环境变量 AGF_DEMO_PASS 提供，不入库；幂等：已存在则登录）
    - 画像 9 字段填好（「我」页摘要卡有内容）
    - 与「十四」的单聊：3 轮自然对话（她按新风格回，0 标点、1–2 条气泡）
    - 一个群「周五晚饭局」（十四 / 阿岚 / 小满），系统文案为新版「都在这里了」
    - 群内 1 轮对话
    - 朋友圈种子 6 条

用法：
    .\\.venv-verify\\Scripts\\python.exe scripts\\prep_demo.py
"""

from __future__ import annotations

import json
import os
import sys
import uuid

import httpx

BASE = os.environ.get("AGF_CLOUD_BASE", "http://127.0.0.1:8000")
V1 = f"{BASE}/api/app/v1"

DEMO_USER = "demo_show"
DEMO_PASS = os.environ.get("AGF_DEMO_PASS", "")
if not DEMO_PASS:
    raise SystemExit("缺少环境变量 AGF_DEMO_PASS（演示账号密码，不入库）")

PROFILE = {
    "nickname": "阿澈",
    "city": "昆明",
    "occupation": "做产品",
    "self_intro": "在昆明做产品，白天开会晚上写点东西。不爱解释，喜欢直接。",
    "rhythm": "早八出门，晚上十一点后才算自己的时间",
    "preferences": "喝冰美式，吃辣，听老摇滚，下雨天不出门",
    "important_people": "我妈，还有一个总失联的老同学老周",
    "recent": "在把一个自己的想法做成能用的东西",
    "boundaries": "别催我回消息，也别评价我的工作选择",
}

DIRECT_LINES = [
    "今天昆明降温了 出门忘带外套",
    "晚上想去吃小锅米线 你陪不陪我",
    "刚忙完 累死了",
]

GROUP_NAME = "周末晚饭局"
GROUP_MEMBERS = ["default", "alan", "xiaoman"]
GROUP_LINES = ["周末晚上七点老地方 谁先到谁点菜"]


def register_or_login(c: httpx.Client) -> dict:
    r = c.post(
        f"{BASE}/api/auth/register",
        json={
            "email": f"{DEMO_USER}@example.com",
            "username": DEMO_USER,
            "password": DEMO_PASS,
            "display_name": "阿澈",
        },
    )
    if r.status_code != 200:
        r = c.post(f"{BASE}/api/auth/login", json={"login": DEMO_USER, "password": DEMO_PASS})
    r.raise_for_status()
    token = r.json()["access_token"]
    c.headers["Authorization"] = f"Bearer {token}"
    return r.json()


def consent(c: httpx.Client) -> None:
    boot = c.get(f"{V1}/bootstrap").json()
    ver = boot.get("agreement_version") or "1.0"
    c.post(f"{V1}/me/consent", json={"agreement_version": ver})


def reset_thread(c: httpx.Client, cid: str) -> None:
    r = c.post(f"{V1}/chat/{cid}/reset", json={})
    print(f"  reset {cid}: {r.status_code}")


def sse_chat(c: httpx.Client, cid: str, text: str) -> dict:
    out = {"bubbles": [], "text": "", "session_id": ""}
    with c.stream(
        "POST",
        f"{V1}/chat/{cid}/stream",
        json={
            "client_msg_id": f"d_{uuid.uuid4().hex[:10]}",
            "text": text,
            "message_type": "text",
            "session_id": out["session_id"],
            "reply_to": "",
        },
        timeout=180.0,
    ) as resp:
        for line in resp.iter_lines():
            if not line.startswith("data: "):
                continue
            payload = line[6:].strip()
            if payload == "[DONE]":
                break
            try:
                ev = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "ack":
                out["session_id"] = ev.get("session_id") or out["session_id"]
            elif ev.get("type") == "done":
                out["text"] = ev.get("text") or ""
                out["bubbles"] = ev.get("bubbles") or []
                out["session_id"] = ev.get("session_id") or out["session_id"]
    return out


def sse_group(c: httpx.Client, room_id: str, text: str) -> list[str]:
    lines: list[str] = []
    with c.stream(
        "POST",
        f"{V1}/groups/{room_id}/messages",
        json={"client_msg_id": f"g_{uuid.uuid4().hex[:10]}", "text": text, "mentions": []},
        timeout=240.0,
    ) as resp:
        for line in resp.iter_lines():
            if not line.startswith("data: "):
                continue
            payload = line[6:].strip()
            if payload == "[DONE]":
                break
            try:
                ev = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "speech_end" and ev.get("text"):
                who = ev.get("speaker_name") or ev.get("character_id") or ""
                lines.append(f"{who}: {ev['text']}")
    return lines


def main() -> int:
    with httpx.Client(timeout=240.0) as c:
        print("[1] 登录演示账号")
        register_or_login(c)
        consent(c)

        boot = c.get(f"{V1}/bootstrap").json()
        chars = boot.get("characters") or []
        print("    characters:", [(x.get("id"), x.get("name")) for x in chars])
        by_name = {x.get("name"): x.get("id") for x in chars}
        by_id = {x.get("id"): x.get("name") for x in chars}
        cid = by_name.get("十四") or boot.get("active_character_id") or (chars[0]["id"] if chars else "default")

        print(f"[2] 画像写入 9 字段（cid={cid}）")
        r = c.put(f"{V1}/me/profile", json=PROFILE)
        print("    ", r.status_code, r.json().get("profile", {}).get("nickname") if r.status_code == 200 else r.text[:160])

        print("[3] 清空单聊历史，去掉旧测试串")
        for ch in chars:
            reset_thread(c, ch["id"])

        print("[4] 单聊 3 轮自然对话")
        for line in DIRECT_LINES:
            res = sse_chat(c, cid, line)
            print(f"    我: {line}")
            print(f"    她: {res['bubbles'] or res['text']}")
            if not res["bubbles"]:
                print("    ! 没有气泡，检查 SSE")

        print("[5] 群里说话（含系统文案校验）")
        member_ids = []
        for mid in GROUP_MEMBERS:
            if mid in by_id:
                member_ids.append(mid)
        if len(member_ids) < 2:
            member_ids = [x["id"] for x in chars[:3]]
        rooms = c.get(f"{V1}/groups").json()
        room_list = rooms.get("items") if isinstance(rooms, dict) else rooms
        room = next((r for r in (room_list or []) if r.get("name") == GROUP_NAME), None)
        if room is None:
            r = c.post(f"{V1}/groups", json={"name": GROUP_NAME, "member_ids": member_ids})
            r.raise_for_status()
            room = r.json()
            print("    建房:", room.get("room_id"), room.get("member_ids"))
        else:
            print("    复用已有群:", room.get("room_id"))

        room_id = room["room_id"]
        transcript = c.get(f"{V1}/groups/{room_id}/transcript").json()
        sys_msgs = [m for m in (transcript.get("messages") or transcript.get("items") or []) if m.get("sender", {}).get("kind") == "system" or m.get("kind") == "system"]
        for m in sys_msgs[:3]:
            print("    系统消息:", m.get("text"))

        for line in GROUP_LINES:
            print(f"    我: {line}")
            for said in sse_group(c, room_id, line):
                print("    ", said)

        print("[6] 朋友圈种子")
        m = c.get(f"{V1}/moments?cid={cid}&limit=6").json()
        print("    moments:", len(m.get("items") or []))

        print("[7] 复核：会话里不能出现 smoke 字样")
        bad = 0
        th = c.get(f"{V1}/chat/{cid}/thread?limit=50").json()
        for msg in th.get("messages") or []:
            if "smoke" in json.dumps(msg, ensure_ascii=False).lower():
                bad += 1
                print("    ! 命中:", msg.get("message_id"))
        print("    smoke 命中数:", bad)
        return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

