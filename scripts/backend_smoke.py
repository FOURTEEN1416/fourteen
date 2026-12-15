r"""后端全链路自检（v17）。

跑法：
    cd D:\Desktop\ai-girlfriend
    $env:AI_GF_ENV='dev'; $env:JWT_SECRET='<dev-jwt-secret>'
    .\.venv-verify\Scripts\python.exe scripts\backend_smoke.py --base http://127.0.0.1:8010

只做真实 HTTP 调用，不 mock。每项输出 PASS/FAIL 与耗时；末尾给出汇总。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

USER = os.environ.get("AGF_SMOKE_USER", "preview_app")
PASS_WORD = os.environ.get("AGF_SMOKE_PASS", "")
if not PASS_WORD:
    raise SystemExit("缺少环境变量 AGF_SMOKE_PASS（测试账号密码，不入库）")
CID = "default"


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.token = ""

    def _req(self, method: str, path: str, body: dict | None = None, raw: bool = False):
        url = f"{self.base}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = resp.read()
            elapsed = (time.time() - t0) * 1000
            if raw:
                return resp.status, payload, elapsed
            return resp.status, json.loads(payload or b"{}"), elapsed

    def get(self, path: str, **kw):
        return self._req("GET", path, **kw)

    def post(self, path: str, body: dict | None = None, **kw):
        return self._req("POST", path, body=body, **kw)


RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    try:
        detail = fn()
        RESULTS.append((name, True, detail or ""))
        print(f"PASS  {name}  {detail or ''}")
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, str(exc)))
        print(f"FAIL  {name}  {exc}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8010")
    args = parser.parse_args()
    c = Client(args.base)

    def login():
        status, data, ms = c.post(
            "/api/auth/login", {"login": USER, "password": PASS_WORD}
        )
        c.token = data["access_token"]
        return f"{status} {data['user']['username']} {ms:.0f}ms"

    check("登录", login)

    def bootstrap():
        s, d, ms = c.get("/api/app/v1/bootstrap")
        assert s == 200
        tag = d["characters"][0]["tagline"]
        assert "内置" not in tag and "默认人设" not in tag, tag
        return f"{len(d['characters'])} 角色 / {len(d['conversations'])} 会话 / {len(d['groups'])} 群 / {ms:.0f}ms"

    check("bootstrap（文案已清洗）", bootstrap)

    def presence():
        s, d, ms = c.get(f"/api/app/v1/presence/{CID}")
        assert s == 200 and d["sentence"]
        assert not any(ch.isdigit() for ch in d["sentence"]), d["sentence"]
        return f"“{d['sentence']}” {d['mood_word']}/{d['energy_word']}"

    check("presence 人话", presence)

    def relationship():
        s, d, ms = c.get(f"/api/app/v1/relationship/{CID}")
        assert s == 200
        return f"{d['days_together']} 天 / {d['message_count']} 条 / {d['stage']}"

    check("relationship", relationship)

    def memories():
        s, d, ms = c.get(f"/api/app/v1/memories?cid={CID}")
        assert s == 200
        return f"{len(d['items'])} 条记忆"

    check("memories", memories)

    def moments():
        s, d, ms = c.get(f"/api/app/v1/moments?cid={CID}")
        assert s == 200 and d["items"], "无动态"
        first = d["items"][0]
        return f"{len(d['items'])} 条 / image_url={'有' if first.get('image_url') else '缺'}"

    check("moments", moments)

    def like():
        s, d, ms = c.get(f"/api/app/v1/moments?cid={CID}")
        mid = d["items"][0]["id"]
        s2, d2, _ = c.post(f"/api/app/v1/moments/{mid}/like", {"on": True})
        assert s2 == 200 and d2["liked"] is True
        return f"{mid} likes={d2['likes']}"

    check("moments 点赞", like)

    def modules():
        s, d, ms = c.get("/api/app/v1/modules")
        assert s == 200 and d["items"], "无模块"
        ids = [m["id"] for m in d["items"]]
        return f"{len(ids)} 个：{','.join(ids)}"

    check("modules", modules)

    def module_run():
        aid = f"act_smoke_{int(time.time())}"
        s, d, _ = c.post(
            f"/api/app/v1/modules/actions/{aid}/run",
            {"module_id": "note", "character_id": CID, "arg": "她周四想吃火锅", "label": "记一笔"},
        )
        assert s == 200, d
        return f"{d.get('status')} {str(d.get('result'))[:24]}"

    check("module run（真执行）", module_run)

    def thread():
        s, d, ms = c.get(f"/api/app/v1/chat/{CID}/thread?limit=5")
        assert s == 200
        items = d.get("messages") or d.get("items") or []
        return f"{len(items)} 条历史"

    check("聊天历史", thread)

    def send_message():
        s, d, _ = c.post(
            f"/api/app/v1/chat/{CID}/messages",
            {"text": "在干嘛呢？", "client_msg_id": f"smoke_{int(time.time())}"},
        )
        assert s == 200, d
        return "已入站"

    check("发消息", send_message)

    def groups():
        s, d, ms = c.get("/api/app/v1/groups")
        assert s == 200
        groups = d.get("groups") or d.get("items") or []
        names = [g.get("name", "") for g in groups]
        return f"{len(groups)} 个：{'、'.join(n for n in names if n) or '（空）'}"

    check("群列表", groups)

    def characters():
        s, d, ms = c.get("/api/app/v1/characters")
        assert s == 200
        rows = d if isinstance(d, list) else d.get("characters") or d.get("items") or []
        return f"{len(rows)} 个角色：{','.join(r['id'] for r in rows)}"

    check("角色列表", characters)

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\n{passed}/{total} 项通过")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
