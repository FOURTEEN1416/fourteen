"""结构化记忆事实层（structured_memory.py）行为契约测试。

被测对象：``shisi/memory/legacy/structured_memory.py`` 的 ``StructuredMemory``。
数据源：真 sqlite（``tmp_path`` 下独立文件），不 mock 被测对象，不触发网络 / LLM。
契约来源：``docs/refactor-2026-12/contracts/S3-structured-memory-facts.md`` §⑥。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from shisi.memory.legacy.structured_memory import StructuredMemory


@pytest.fixture()
def sm(tmp_path: Path) -> StructuredMemory:
    """每个测试独立 sqlite 文件，结束后关闭连接，不留残留。"""
    instance = StructuredMemory(db_path=str(tmp_path / "facts.db"))
    try:
        yield instance
    finally:
        instance.close()


def _raw_fact(sm: StructuredMemory, fact_id: int) -> dict[str, Any]:
    with sm._conn() as conn:
        row = conn.execute(
            "SELECT * FROM user_facts WHERE id = ?", (fact_id,)
        ).fetchone()
        return dict(row) if row is not None else {}


# ---------------------------------------------------------------------------
# 1. add_fact：空 / 纯空白文本返回 -1
# 契约来源 S3-⑥-1
# ---------------------------------------------------------------------------
def test_add_fact_rejects_empty_and_blank_text(sm: StructuredMemory) -> None:
    assert sm.add_fact("") == -1
    assert sm.add_fact("   ") == -1
    assert sm.add_fact("\n\t  ") == -1


# ---------------------------------------------------------------------------
# 2. add_fact / add_fact_receipt：首次写入返回正整数 fact_id，
#    回执 action=="inserted"，dict 含 fact_id 与 action 键
# 契约来源 S3-⑥-2
# ---------------------------------------------------------------------------
def test_add_fact_inserted_receipt_carries_fact_id_and_action(
    sm: StructuredMemory,
) -> None:
    receipt = sm.add_fact_receipt(
        "用户喜欢周末去爬山", user_key="u-a"
    )
    assert "fact_id" in receipt and "action" in receipt
    assert receipt["action"] == "inserted"
    assert isinstance(receipt["fact_id"], int) and receipt["fact_id"] > 0

    fact_id = sm.add_fact("用户养了一只橘猫", user_key="u-a")
    assert isinstance(fact_id, int) and fact_id > 0

    row = _raw_fact(sm, fact_id)
    assert row.get("fact") == "用户养了一只橘猫"
    assert row.get("status") == "active"
    assert row.get("access_count") == 0


# ---------------------------------------------------------------------------
# 3. add_fact_receipt：近重复写入走 reinforced，
#    confidence 取两者 max，access_count 递增
# 契约来源 S3-⑥-2
# ---------------------------------------------------------------------------
def test_reinforced_receipt_takes_max_confidence_and_bumps_access(
    sm: StructuredMemory,
) -> None:
    first = sm.add_fact_receipt(
        "用户喜欢喝咖啡", confidence=0.3, user_key="u-a"
    )
    assert first["action"] == "inserted"
    fact_id = first["fact_id"]

    # 归一化后与既有事实等价（大小写 / 空白 / 句末标点差异）
    second = sm.add_fact_receipt(
        "用户喜欢喝咖啡。", confidence=0.9, user_key="u-a"
    )
    assert second["action"] == "reinforced"
    assert second["fact_id"] == fact_id

    row = _raw_fact(sm, fact_id)
    # confidence 取 max(0.3, 0.9)
    assert row["confidence"] == pytest.approx(0.9)
    # access_count 在既有值基础上 +1（首次为 0 → 1）
    assert row["access_count"] == 1


# ---------------------------------------------------------------------------
# 4. get_facts：只返回 status='active' 且 confidence >= min_confidence 的行；
#    user_key 身份组过滤生效（另一 user_key 的事实不可见）
# 契约来源 S3-⑥-3
# ---------------------------------------------------------------------------
def test_get_facts_filters_active_confidence_and_identity(
    sm: StructuredMemory,
) -> None:
    a = sm.add_fact("用户常去图书馆自习", confidence=0.6, user_key="u-a")
    b = sm.add_fact("用户每天早上跑步", confidence=0.9, user_key="u-b")
    low = sm.add_fact("用户偶尔看电影", confidence=0.25, user_key="u-a")

    # 低置信度被 min_confidence 过滤
    rows_a = sm.get_facts(user_key="u-a", min_confidence=0.5)
    assert [r["id"] for r in rows_a] == [a]

    # 身份组隔离：u-b 的事实不出现在 u-a 视图
    facts_a = {r["fact"] for r in rows_a}
    assert "用户每天早上跑步" not in facts_a

    # 另一身份组视角下，看不到 u-a 的事实
    rows_b = sm.get_facts(user_key="u-b", min_confidence=0.0)
    assert [r["id"] for r in rows_b] == [b]

    # 归档（status 非 active）的行即使置信度达标也被排除
    with sm._conn(write=True) as conn:
        conn.execute(
            "UPDATE user_facts SET status = 'archived' WHERE id = ?", (b,)
        )
        conn.commit()
    rows_b_after = sm.get_facts(user_key="u-b", min_confidence=0.0)
    assert rows_b_after == []

    # 低置信度行原样保留在库中（只是不被视图选出）
    assert _raw_fact(sm, low)["confidence"] == pytest.approx(0.25)


# ---------------------------------------------------------------------------
# 5. search_facts：能命中刚写入的关键词；结果同样受 status / 归属过滤
# 契约来源 S3-⑥-4
# ---------------------------------------------------------------------------
def test_search_facts_hits_keyword_and_respects_owner_status(
    sm: StructuredMemory,
) -> None:
    sm.add_fact("周末喜欢去爬西山", user_key="u-a")
    sm.add_fact("周末喜欢在滇池边散步", user_key="u-b")

    hits = sm.search_facts("西山", user_key="u-a")
    assert len(hits) == 1
    assert "西山" in hits[0]["fact"]

    # 归属过滤：u-b 视角检索不到 u-a 的事实
    assert sm.search_facts("西山", user_key="u-b") == []

    # status 过滤：归档后检索同样不可见
    with sm._conn(write=True) as conn:
        conn.execute(
            "UPDATE user_facts SET status = 'archived' "
            "WHERE fact = '周末喜欢去爬西山'"
        )
        conn.commit()
    assert sm.search_facts("西山", user_key="u-a") == []


# ---------------------------------------------------------------------------
# 6. delete_fact：跨身份组删除被拒绝返回 False；
#    本组删除成功返回 True，回收站里能查到该行
# 契约来源 S3-⑥-5
# ---------------------------------------------------------------------------
def test_delete_fact_rejects_cross_group_and_recycles_within_group(
    sm: StructuredMemory,
) -> None:
    fact_id = sm.add_fact("用户的生日是五月", user_key="u-a")

    # 跨身份组删除：拒绝
    assert sm.delete_fact(fact_id, user_key="u-b") is False
    assert _raw_fact(sm, fact_id) != {}

    # 待删行不存在：返回 False
    assert sm.delete_fact(999999, user_key="u-a") is False

    # 本组删除：成功，主表移除，回收站留存
    assert sm.delete_fact(fact_id, user_key="u-a") is True
    assert _raw_fact(sm, fact_id) == {}

    with sm._conn() as conn:
        recycle = conn.execute(
            "SELECT * FROM memory_recycle_bin WHERE memory_id = ?",
            (str(fact_id),),
        ).fetchone()
    assert recycle is not None
    assert recycle["character_id"] == "user_fact:u-a"
    assert recycle["restored"] == 0


# ---------------------------------------------------------------------------
# 7. update_fact_confidence / increment_fact_access：
#    前者只改 confidence 与 updated_at；后者对给定 id 列表 access_count +1，
#    空列表返回 0
# 契约来源 S3-⑥-6
# ---------------------------------------------------------------------------
def test_update_confidence_only_and_increment_access_counts(
    sm: StructuredMemory,
) -> None:
    id_a = sm.add_fact("用户爱吃辣", user_key="u-a")
    id_b = sm.add_fact("用户不爱吃甜食", user_key="u-a")

    before = _raw_fact(sm, id_a)
    sm.update_fact_confidence(id_a, 0.95)
    after = _raw_fact(sm, id_a)

    # 仅 confidence 与 updated_at 变化，其余列不动
    assert after["confidence"] == pytest.approx(0.95)
    assert after["fact"] == before["fact"]
    assert after["access_count"] == before["access_count"] == 0
    assert after["user_key"] == before["user_key"]

    # 批量访问计数：命中两行，各 +1
    touched = sm.increment_fact_access([id_a, id_b])
    assert touched == 2
    assert _raw_fact(sm, id_a)["access_count"] == 1
    assert _raw_fact(sm, id_b)["access_count"] == 1

    # 空列表直接返回 0
    assert sm.increment_fact_access([]) == 0


# ---------------------------------------------------------------------------
# 8. purge_expired_recycle_bin：返回 dict 必含 expired / deleted / backup 键；
#    空库时计数为 0 且不抛异常；超期行先备份再物理删除
# 契约来源 S3-⑥-7
# ---------------------------------------------------------------------------
def test_purge_expired_recycle_bin_returns_dict_keys(
    sm: StructuredMemory, tmp_path: Path
) -> None:
    # 空库：三键齐全，计数为 0，backup 为 None
    empty = sm.purge_expired_recycle_bin(backup_dir=str(tmp_path / "bak"))
    assert {"expired", "deleted", "backup"} <= set(empty)
    assert empty["expired"] == 0
    assert empty["deleted"] == 0
    assert empty["backup"] is None

    # 写入一行 restore_before 早已过期的回收站记录
    old = (datetime.now() - timedelta(days=60)).strftime("%Y-%m-%d %H:%M:%S")
    with sm._conn(write=True) as conn:
        conn.execute(
            "INSERT INTO memory_recycle_bin "
            "(character_id, memory_id, memory_content, deleted_at, "
            "restore_before, restored) VALUES (?, ?, ?, ?, ?, 0)",
            ("user_fact:u-a", "1", '{"fact":"过期事实"}', old, old),
        )
        conn.commit()

    result = sm.purge_expired_recycle_bin(grace_days=7, backup_dir=str(tmp_path / "bak"))
    assert {"expired", "deleted", "backup"} <= set(result)
    assert result["expired"] == 1
    assert result["deleted"] == 1
    assert result["backup"] is not None
    assert Path(result["backup"]).exists()

    with sm._conn() as conn:
        leftover = conn.execute(
            "SELECT COUNT(*) FROM memory_recycle_bin"
        ).fetchone()[0]
    assert leftover == 0


# ---------------------------------------------------------------------------
# 9. prune_deletion_watermarks：返回 dict 必含 candidates / pruned / backup 键；
#    空库时计数为 0 且不抛异常
# 契约来源 S3-⑥-8
# ---------------------------------------------------------------------------
def test_prune_deletion_watermarks_returns_dict_keys(
    sm: StructuredMemory, tmp_path: Path
) -> None:
    result = sm.prune_deletion_watermarks(backup_dir=str(tmp_path / "bak"))
    assert {"candidates", "pruned", "backup"} <= set(result)
    assert result["candidates"] == 0
    assert result["pruned"] == 0
    assert result["backup"] is None
