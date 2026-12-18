"""剧情线编辑器 BFF（1.8.0，P1-2）契约测试。

覆盖：章节 / 节点 / 走向三类 CRUD 往返；检测返回结构（level/code/message/node_id）；
写后世界线回放可见；跨用户隔离；不可见角色 404。
LLM 不参与：检测走 `StorylineDetector` 纯规则，写库落临时 sqlite（conftest 隔离）。
"""

from __future__ import annotations

import asyncio
import uuid

import httpx

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_relationship, routes_storyline_bff, routes_world
from api.consent import CURRENT_AGREEMENT_VERSION
from api.database import init_db

CID = "default"


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_storyline_bff.router, prefix=API_PREFIX)
    app.include_router(routes_world.router, prefix=API_PREFIX)
    app.include_router(routes_relationship.router, prefix=API_PREFIX)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(c: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    tag = uuid.uuid4().hex[:10]
    reg = await c.post(
        "/api/auth/register",
        json={
            "email": f"sl_{tag}@example.com",
            "username": f"sl_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"sl_{tag}",
        },
    )
    assert reg.status_code == 200, reg.text
    body = reg.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    ok = await c.post(
        f"{API_PREFIX}/me/consent",
        headers=headers,
        json={"agreement_version": CURRENT_AGREEMENT_VERSION},
    )
    assert ok.status_code == 200, ok.text
    return headers, int(body["user"]["id"])


# ── 章节 ──────────────────────────────────────────────────────────────


def test_chapter_crud_roundtrip() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)

            created = await c.post(
                f"{API_PREFIX}/storyline/{CID}/chapters",
                headers=headers,
                json={"title": "初遇", "stage": "初识", "summary": "开场章节", "order": 1,
                      "enabled": True, "condition": "开局"},
            )
            assert created.status_code == 200, created.text
            chapter = created.json()
            assert chapter["id"].startswith("ch_")
            assert chapter["title"] == "初遇"
            assert chapter["stage"] == "初识"
            assert chapter["summary"] == "开场章节"
            assert chapter["order"] == 1
            assert chapter["enabled"] is True
            assert chapter["condition"] == "开局"

            tree = await c.get(f"{API_PREFIX}/storyline/{CID}", headers=headers)
            assert tree.status_code == 200, tree.text
            chapters = tree.json()["chapters"]
            assert len(chapters) == 1
            assert chapters[0]["id"] == chapter["id"]
            assert chapters[0]["title"] == "初遇"

            updated = await c.put(
                f"{API_PREFIX}/storyline/{CID}/chapters/{chapter['id']}",
                headers=headers,
                json={"title": "重逢", "stage": "熟悉", "summary": "改后章节", "order": 2,
                      "enabled": False, "condition": "重逢后"},
            )
            assert updated.status_code == 200, updated.text
            after = updated.json()
            assert after["title"] == "重逢"
            assert after["stage"] == "熟悉"
            assert after["summary"] == "改后章节"
            assert after["order"] == 2
            assert after["enabled"] is False
            assert after["condition"] == "重逢后"

            tree2 = await c.get(f"{API_PREFIX}/storyline/{CID}", headers=headers)
            assert tree2.json()["chapters"][0]["title"] == "重逢"

            deleted = await c.delete(
                f"{API_PREFIX}/storyline/{CID}/chapters/{chapter['id']}",
                headers=headers,
            )
            assert deleted.status_code == 200, deleted.text
            assert deleted.json()["deleted"] is True
            assert deleted.json()["id"] == chapter["id"]

            tree3 = await c.get(f"{API_PREFIX}/storyline/{CID}", headers=headers)
            assert tree3.json()["chapters"] == []

    asyncio.run(_run())


# ── 节点 ──────────────────────────────────────────────────────────────


def test_node_crud_roundtrip() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            ch = (await c.post(
                f"{API_PREFIX}/storyline/{CID}/chapters",
                headers=headers,
                json={"title": "门铃"},
            )).json()

            created = await c.post(
                f"{API_PREFIX}/storyline/{CID}/nodes",
                headers=headers,
                json={"chapter_id": ch["id"], "title": "门铃响", "detail": "她开门",
                      "tone": "轻快", "order": 1, "enabled": True, "condition": "白天"},
            )
            assert created.status_code == 200, created.text
            node = created.json()
            assert node["id"].startswith("nd_")
            assert node["chapter_id"] == ch["id"]
            assert node["title"] == "门铃响"
            assert node["detail"] == "她开门"
            assert node["tone"] == "轻快"
            assert node["condition"] == "白天"
            assert node["enabled"] is True

            tree = await c.get(f"{API_PREFIX}/storyline/{CID}", headers=headers)
            nodes = tree.json()["nodes"]
            assert len(nodes) == 1
            assert nodes[0]["id"] == node["id"]

            updated = await c.put(
                f"{API_PREFIX}/storyline/{CID}/nodes/{node['id']}",
                headers=headers,
                json={"title": "敲门声", "detail": "改后内容", "tone": "温柔",
                      "condition": "傍晚", "enabled": False},
            )
            assert updated.status_code == 200, updated.text
            after = updated.json()
            assert after["title"] == "敲门声"
            assert after["detail"] == "改后内容"
            assert after["tone"] == "温柔"
            assert after["condition"] == "傍晚"
            assert after["enabled"] is False

            deleted = await c.delete(
                f"{API_PREFIX}/storyline/{CID}/nodes/{node['id']}",
                headers=headers,
            )
            assert deleted.status_code == 200, deleted.text
            tree2 = await c.get(f"{API_PREFIX}/storyline/{CID}", headers=headers)
            assert tree2.json()["nodes"] == []

    asyncio.run(_run())


# ── 走向（分支）───────────────────────────────────────────────────────


def test_branch_crud_roundtrip() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            ch = (await c.post(
                f"{API_PREFIX}/storyline/{CID}/chapters",
                headers=headers,
                json={"title": "雨日"},
            )).json()
            node_a = (await c.post(
                f"{API_PREFIX}/storyline/{CID}/nodes",
                headers=headers,
                json={"chapter_id": ch["id"], "title": "屋檐下"},
            )).json()
            node_b = (await c.post(
                f"{API_PREFIX}/storyline/{CID}/nodes",
                headers=headers,
                json={"chapter_id": ch["id"], "title": "共伞走"},
            )).json()

            created = await c.post(
                f"{API_PREFIX}/storyline/{CID}/branches",
                headers=headers,
                json={"node_id": node_a["id"], "next_node_id": node_b["id"],
                      "label": "递伞", "condition": "下雨", "order": 1, "enabled": True},
            )
            assert created.status_code == 200, created.text
            branch = created.json()
            assert branch["id"].startswith("br_")
            assert branch["node_id"] == node_a["id"]
            assert branch["next_node_id"] == node_b["id"]
            assert branch["label"] == "递伞"
            assert branch["condition"] == "下雨"
            assert branch["enabled"] is True

            tree = await c.get(f"{API_PREFIX}/storyline/{CID}", headers=headers)
            branches = tree.json()["branches"]
            assert len(branches) == 1
            assert branches[0]["id"] == branch["id"]

            updated = await c.put(
                f"{API_PREFIX}/storyline/{CID}/branches/{branch['id']}",
                headers=headers,
                json={"label": "共伞", "condition": "雪天", "enabled": False},
            )
            assert updated.status_code == 200, updated.text
            after = updated.json()
            assert after["label"] == "共伞"
            assert after["condition"] == "雪天"
            assert after["enabled"] is False

            deleted = await c.delete(
                f"{API_PREFIX}/storyline/{CID}/branches/{branch['id']}",
                headers=headers,
            )
            assert deleted.status_code == 200, deleted.text
            tree2 = await c.get(f"{API_PREFIX}/storyline/{CID}", headers=headers)
            assert tree2.json()["branches"] == []

    asyncio.run(_run())


# ── 检测 ──────────────────────────────────────────────────────────────


def test_detect_returns_structure_and_issues() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)

            # 空树：给出「还没有章节」警告
            empty = await c.post(f"{API_PREFIX}/storyline/{CID}/detect", headers=headers)
            assert empty.status_code == 200, empty.text
            body = empty.json()
            assert {"has_storyline", "confidence", "matched_patterns", "suggested", "issues"} <= set(body)
            assert isinstance(body["has_storyline"], bool)
            assert isinstance(body["confidence"], float)
            assert isinstance(body["matched_patterns"], list)
            issues = body["issues"]
            assert len(issues) == 1
            assert issues[0]["level"] == "warning"
            assert issues[0]["code"] == "tree/empty"
            assert "章节" in issues[0]["message"]
            assert issues[0]["node_id"] is None
            assert issues[0]["chapter_id"] is None

            # 构造缺条件的走向：检测出 warning 且带 node_id
            ch = (await c.post(
                f"{API_PREFIX}/storyline/{CID}/chapters",
                headers=headers,
                json={"title": "旧时光"},
            )).json()
            node_a = (await c.post(
                f"{API_PREFIX}/storyline/{CID}/nodes",
                headers=headers,
                json={"chapter_id": ch["id"], "title": "长椅"},
            )).json()
            node_b = (await c.post(
                f"{API_PREFIX}/storyline/{CID}/nodes",
                headers=headers,
                json={"chapter_id": ch["id"], "title": "并肩"},
            )).json()
            branch = (await c.post(
                f"{API_PREFIX}/storyline/{CID}/branches",
                headers=headers,
                json={"node_id": node_a["id"], "next_node_id": node_b["id"], "label": "坐下"},
            )).json()

            second = await c.post(f"{API_PREFIX}/storyline/{CID}/detect", headers=headers)
            assert second.status_code == 200, second.text
            issues2 = second.json()["issues"]
            branch_warn = next(p for p in issues2 if p["node_id"] == branch["id"])
            assert branch_warn["level"] == "warning"
            assert branch_warn["code"] == "branch/no-condition"
            assert "条件" in branch_warn["message"]

    asyncio.run(_run())


# ── 写后回放可见 ────────────────────────────────────────────────────────


def test_write_then_world_replay_visible() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            chapter = (await c.post(
                f"{API_PREFIX}/storyline/{CID}/chapters",
                headers=headers,
                json={"title": "海边约定", "summary": "剧情线新章节"},
            )).json()

            replay = await c.get(f"{API_PREFIX}/world/{CID}/replay", headers=headers)
            assert replay.status_code == 200, replay.text
            events = replay.json()["events"]
            assert events, "写入剧情线后回放应有事件"
            mine = [e for e in events if e["action"] == chapter["title"]]
            assert mine, f"回放里找不到章节标题：{events}"
            assert chapter["id"] in mine[0]["effect"]

    asyncio.run(_run())


# ── 跨用户隔离 ──────────────────────────────────────────────────────────


def test_cross_user_isolation() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers_a, _a = await _register(c)
            headers_b, _b = await _register(c)

            chapter = (await c.post(
                f"{API_PREFIX}/storyline/{CID}/chapters",
                headers=headers_a,
                json={"title": "A 专属章节"},
            )).json()
            node = (await c.post(
                f"{API_PREFIX}/storyline/{CID}/nodes",
                headers=headers_a,
                json={"chapter_id": chapter["id"], "title": "A 节点"},
            )).json()

            tree_b = await c.get(f"{API_PREFIX}/storyline/{CID}", headers=headers_b)
            assert tree_b.status_code == 200, tree_b.text
            assert tree_b.json()["chapters"] == []
            assert tree_b.json()["nodes"] == []
            assert tree_b.json()["branches"] == []

            detect_b = await c.post(f"{API_PREFIX}/storyline/{CID}/detect", headers=headers_b)
            issues_b = detect_b.json()["issues"]
            assert any("章节" in p["message"] for p in issues_b)
            assert not any(p["node_id"] in {chapter["id"], node["id"]} for p in issues_b)

    asyncio.run(_run())


# ── 不可见角色 404 ─────────────────────────────────────────────────────


def test_unknown_character_returns_404() -> None:
    async def _run() -> None:
        async with await _client() as c:
            headers, _uid = await _register(c)
            r = await c.get(f"{API_PREFIX}/storyline/nobody-character-xyz", headers=headers)
            assert r.status_code == 404, r.text
            assert r.json()["error_code"] == "APP_CHARACTER_NOT_FOUND"

    asyncio.run(_run())
