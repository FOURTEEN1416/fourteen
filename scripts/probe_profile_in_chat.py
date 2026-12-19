"""端到端验证：账号级画像是否真的影响她的回答（不是「只写进库」）。

做法：配置里写了一个只有画像才知道的事实（总失联的老同学＝老周），
然后只问一句与画像强相关、但对话历史里没出现过的话。她答出「老周」，
才说明画像真的进了 system prompt。
"""

from __future__ import annotations

import json
import os
import uuid

import httpx

BASE = os.environ.get("AGF_CLOUD_BASE", "http://127.0.0.1:8000")
V1 = f"{BASE}/api/app/v1"
USER = "demo_show"
PASS = os.environ.get("AGF_DEMO_PASS", "")
if not PASS:
    raise SystemExit("缺少环境变量 AGF_DEMO_PASS（演示账号密码，不入库）")


def sse(c: httpx.Client, cid: str, text: str) -> dict:
    out = {"bubbles": [], "text": ""}
    with c.stream(
        "POST",
        f"{V1}/chat/{cid}/stream",
        json={
            "client_msg_id": f"p_{uuid.uuid4().hex[:10]}",
            "text": text,
            "message_type": "text",
            "session_id": "",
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
            if ev.get("type") == "done":
                out["bubbles"] = ev.get("bubbles") or []
                out["text"] = ev.get("text") or ""
    return out


def main() -> int:
    with httpx.Client(timeout=180.0) as c:
        tok = c.post(f"{BASE}/api/auth/login", json={"login": USER, "password": PASS}).json()[
            "access_token"
        ]
        c.headers["Authorization"] = f"Bearer {tok}"

        prof = c.get(f"{V1}/me/profile").json()["profile"]
        print("画像 重要的人 =", prof.get("important_people"))
        print("画像 城市 =", prof.get("city"), "/ 职业 =", prof.get("occupation"))

        cid = c.get(f"{V1}/bootstrap").json().get("active_character_id") or "default"

        q1 = "我那个老同学叫什么来着 就是总失联那个"
        r1 = sse(c, cid, q1)
        print("问:", q1)
        print("答:", r1["bubbles"] or r1["text"])

        q2 = "我在哪个城市 做什么的"
        r2 = sse(c, cid, q2)
        print("问:", q2)
        print("答:", r2["bubbles"] or r2["text"])

        joined = "".join((r1["bubbles"] or []) + (r2["bubbles"] or []))
        ok_name = "老周" in joined
        ok_city = "昆明" in joined
        print()
        print(f"[{'PASS' if ok_name else 'FAIL'}] 画像里的「老周」被说出来")
        print(f"[{'PASS' if ok_city else 'FAIL'}] 画像里的「昆明」被说出来")
        return 0 if (ok_name or ok_city) else 1


if __name__ == "__main__":
    raise SystemExit(main())
