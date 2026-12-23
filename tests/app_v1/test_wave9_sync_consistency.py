"""wave9 多端一致性加固测试。

覆盖（均以真实 BFF 路由 + sqlite 持久层为准，不 mock 存储）：
- 服务端权威版本号单调递增；陈旧写（base_version 落后）回执 stale=True；
- 软删除墓碑：全量拉取不含墓碑，增量拉取（since_version）下发墓碑供各端清缓存；
- 增量拉取只返回版本号更新的行；
- 字段级合并：只改一个字段不冲掉其他字段；
- 批量头像写入 SQL 次数不随条目数线性增长（N+1 消除）；
- 墓碑 / 偏好跨用户隔离。
"""

from __future__ import annotations

import asyncio
import sqlite3
import uuid
from typing import Any

import httpx

from api.app_factory import create_api_app
from api.app_v1 import API_PREFIX, routes_account_v18, routes_sync_v18, store_v18_sync
from api.database import init_db


async def _client() -> httpx.AsyncClient:
    await init_db()
    app = create_api_app()
    app.include_router(routes_account_v18.router, prefix=API_PREFIX)
    app.include_router(routes_sync_v18.router, prefix=API_PREFIX)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(c: httpx.AsyncClient) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:10]
    r = await c.post(
        f"{API_PREFIX}/account/register",
        json={
            "login": f"wave9_{tag}@example.com",
            "username": f"wave9_{tag}",
            "password": "Passw0rd!123",
            "display_name": f"wave9_{tag}",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_legacy_db_without_version_column_migrates_before_index(tmp_path, monkeypatch) -> None:
    """老库既有表无 version/deleted_at 列时，必须先补列再建索引（防线上 500）。"""
    from api.app_v1 import store

    legacy_db = tmp_path / "legacy.db"
    with sqlite3.connect(legacy_db) as conn:
        conn.execute(
            "CREATE TABLE app_v18_thread_prefs("
            "user_id INTEGER NOT NULL, thread_id TEXT NOT NULL,"
            "pinned INTEGER NOT NULL DEFAULT 0, muted INTEGER NOT NULL DEFAULT 0,"
            "draft TEXT NOT NULL DEFAULT '', alert INTEGER NOT NULL DEFAULT 1,"
            "background TEXT NOT NULL DEFAULT '', updated_at INTEGER NOT NULL,"
            "PRIMARY KEY (user_id, thread_id))"
        )
        conn.execute(
            "CREATE TABLE app_v18_avatar_override("
            "user_id INTEGER NOT NULL, character_id TEXT NOT NULL,"
            "media_id TEXT NOT NULL DEFAULT '', updated_at INTEGER NOT NULL,"
            "PRIMARY KEY (user_id, character_id))"
        )
        conn.execute(
            "INSERT INTO app_v18_thread_prefs(user_id,thread_id,pinned,updated_at) VALUES(72,'t1',1,100)"
        )
        conn.execute(
            "INSERT INTO app_v18_avatar_override(user_id,character_id,media_id,updated_at) VALUES(72,'c1','m1',100)"
        )

    monkeypatch.setattr(store, "db_path", lambda: legacy_db)
    monkeypatch.setattr(store_v18_sync, "_DB_INIT", set())

    threads = store_v18_sync.list_thread_prefs(72)
    avatars = store_v18_sync.list_avatars(72)
    assert len(threads) == 1 and threads[0]["thread_id"] == "t1" and threads[0]["version"] == 1
    assert len(avatars) == 1 and avatars[0]["character_id"] == "c1" and avatars[0]["version"] == 1
    # 增量查询走 idx_*_uv 索引同样可用。
    assert store_v18_sync.list_thread_prefs(72, since_version=0)[0]["thread_id"] == "t1"


def test_version_monotonic_and_stale_flag() -> None:
    async def _run() -> None:
        async with await _client() as c:
            reg = await _register(c)
            headers = _auth(reg["access_token"])

            put1 = await c.put(
                f"{API_PREFIX}/sync/threads/v1",
                headers=headers,
                json={"pinned": True, "draft": "草稿一", "updated_at": 1000},
            )
            t1 = put1.json()["thread"]
            assert t1["version"] == 1
            assert t1["stale"] is False

            # 第二次写入：版本号 +1，base_version 带当前版本不算陈旧。
            put2 = await c.put(
                f"{API_PREFIX}/sync/threads/v1",
                headers=headers,
                json={"draft": "草稿二", "updated_at": 2000, "base_version": 1},
            )
            t2 = put2.json()["thread"]
            assert t2["version"] == 2
            assert t2["stale"] is False
            assert t2["pinned"] is True  # 未传字段保留

            # 旧客户端拿 v1 版本号再写：服务端判定陈旧，回执 stale=True。
            put3 = await c.put(
                f"{API_PREFIX}/sync/threads/v1",
                headers=headers,
                json={"muted": True, "updated_at": 3000, "base_version": 1},
            )
            t3 = put3.json()["thread"]
            assert t3["version"] == 3
            assert t3["stale"] is True
            # 字段级合并：草稿 / 置顶 / 提醒仍在
            assert t3["draft"] == "草稿二"
            assert t3["pinned"] is True

    asyncio.run(_run())


def test_tombstone_full_pull_excluded_incremental_returns() -> None:
    async def _run() -> None:
        async with await _client() as c:
            reg = await _register(c)
            headers = _auth(reg["access_token"])

            await c.put(
                f"{API_PREFIX}/sync/threads/ghost",
                headers=headers,
                json={"pinned": True, "updated_at": 1000},
            )
            deleted = await c.delete(f"{API_PREFIX}/sync/threads/ghost", headers=headers)
            assert deleted.json()["deleted"] is True

            # 全量拉取：墓碑不外泄，新安装端看不到已删行。
            full = await c.get(f"{API_PREFIX}/sync/threads", headers=headers)
            assert full.json()["threads"] == []

            # 增量拉取：墓碑随 since_version 下发，供另一端清本地缓存。
            inc = await c.get(
                f"{API_PREFIX}/sync/threads",
                headers=headers,
                params={"since_version": 0},
            )
            rows = inc.json()["threads"]
            assert len(rows) == 1
            assert rows[0]["thread_id"] == "ghost"
            assert rows[0]["deleted"] is True
            assert rows[0]["version"] >= 2

    asyncio.run(_run())


def test_incremental_pull_only_newer_versions() -> None:
    async def _run() -> None:
        async with await _client() as c:
            reg = await _register(c)
            headers = _auth(reg["access_token"])

            await c.put(
                f"{API_PREFIX}/sync/threads/a",
                headers=headers,
                json={"draft": "A", "updated_at": 1000},
            )
            await c.put(
                f"{API_PREFIX}/sync/threads/b",
                headers=headers,
                json={"draft": "B", "updated_at": 1000},
            )
            # 只更新 a
            await c.put(
                f"{API_PREFIX}/sync/threads/a",
                headers=headers,
                json={"draft": "A2", "updated_at": 2000},
            )

            inc = await c.get(
                f"{API_PREFIX}/sync/threads",
                headers=headers,
                params={"since_version": 1},
            )
            ids = {t["thread_id"] for t in inc.json()["threads"]}
            assert ids == {"a"}

    asyncio.run(_run())


def test_field_level_merge_keeps_untouched_fields() -> None:
    async def _run() -> None:
        async with await _client() as c:
            reg = await _register(c)
            headers = _auth(reg["access_token"])

            await c.put(
                f"{API_PREFIX}/sync/threads/m",
                headers=headers,
                json={
                    "pinned": True,
                    "draft": "保留草稿",
                    "alert": False,
                    "background": "warm",
                    "updated_at": 1000,
                },
            )
            # 只切免打扰：其余字段不得被整行覆盖回默认。
            await c.put(
                f"{API_PREFIX}/sync/threads/m",
                headers=headers,
                json={"muted": True, "updated_at": 2000},
            )
            full = await c.get(f"{API_PREFIX}/sync/threads", headers=headers)
            m = next(t for t in full.json()["threads"] if t["thread_id"] == "m")
            assert m["muted"] is True
            assert m["pinned"] is True
            assert m["draft"] == "保留草稿"
            assert m["alert"] is False
            assert m["background"] == "warm"

    asyncio.run(_run())


def test_bulk_avatar_sql_count_not_linear() -> None:
    """批量写入 20 条头像：SQL 语句数为常数级，不随条目数线性增长（N+1 消除）。"""

    async def _run() -> None:
        async with await _client() as c:
            reg = await _register(c)
            user_id = int(reg["user"]["id"])

        # 直接在持久层计数（绕过 HTTP），tmp 库由 conftest 隔离。
        # sqlite3.Connection 实例/类属性均不可写，trace 回调又按 SQL 形态去重，
        # 因此在池里预置一个代理连接，统计 execute / executemany 调用次数。
        from api.app_v1 import _db, store

        counter: dict[str, int] = {"execute": 0, "executemany": 0}

        class _CountingConn:
            def __init__(self, real: sqlite3.Connection) -> None:
                self._real = real

            def execute(self, *args: Any, **kwargs: Any) -> Any:
                counter["execute"] += 1
                return self._real.execute(*args, **kwargs)

            def executemany(self, *args: Any, **kwargs: Any) -> Any:
                counter["executemany"] += 1
                return self._real.executemany(*args, **kwargs)

            def __enter__(self) -> _CountingConn:
                self._real.__enter__()
                return self

            def __exit__(self, *exc: Any) -> None:
                self._real.__exit__(*exc)

            def __getattr__(self, name: str) -> Any:
                return getattr(self._real, name)

        key = str(store.db_path().resolve())
        real = sqlite3.connect(key, timeout=10.0, check_same_thread=False)
        real.row_factory = sqlite3.Row
        original_pool = _db._local.__dict__.get("_pool")
        _db._local._pool = {key: _CountingConn(real)}
        try:
            bulk_items = [
                {"character_id": f"cid-{i}", "media_id": f"media-{i}", "updated_at": 1000 + i}
                for i in range(20)
            ]
            store_v18_sync.put_avatars_bulk(user_id, bulk_items)
            bulk_execute, bulk_exec_many = counter["execute"], counter["executemany"]

            counter["execute"] = 0
            counter["executemany"] = 0
            legacy_items = [
                {"character_id": f"legacy-{i}", "media_id": f"l-{i}", "updated_at": 2000 + i}
                for i in range(20)
            ]
            for it in legacy_items:
                store_v18_sync.put_avatar(
                    user_id, it["character_id"], it["media_id"], it["updated_at"]
                )
            legacy_execute = counter["execute"]

            saved = store_v18_sync.put_avatars_bulk(user_id, bulk_items)
            assert len(saved) == 20
            # 批量路径：1 次现存行 SELECT + 1 次 executemany + 1 次 IN 回读，execute ≤2；
            # 旧逐条路径每条 3 次 execute（SELECT+INSERT+SELECT），随条目数线性增长。
            assert bulk_execute <= 2
            assert bulk_exec_many <= 1
            assert legacy_execute > bulk_execute
        finally:
            if original_pool is None:
                _db._local.__dict__.pop("_pool", None)
            else:
                _db._local._pool = original_pool
            real.close()

    asyncio.run(_run())


def test_tombstone_isolated_by_user() -> None:
    async def _run() -> None:
        async with await _client() as c:
            a = await _register(c)
            b = await _register(c)
            ha, hb = _auth(a["access_token"]), _auth(b["access_token"])

            await c.put(
                f"{API_PREFIX}/sync/threads/iso-a",
                headers=ha,
                json={"pinned": True, "updated_at": 1000},
            )
            await c.delete(f"{API_PREFIX}/sync/threads/iso-a", headers=ha)

            # B 的全量 / 增量都看不到 A 的墓碑。
            inc_b = await c.get(
                f"{API_PREFIX}/sync/threads", headers=hb, params={"since_version": 0}
            )
            assert inc_b.json()["threads"] == []

    asyncio.run(_run())
