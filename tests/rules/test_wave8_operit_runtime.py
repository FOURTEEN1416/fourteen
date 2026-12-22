"""Operit 执行件 + heavy 路由三级降级的真实行为测试。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from orchestrator.runtime_router import execute_heavy_task, is_heavy_task, route_task_detail
from services.operit_graph_memory import GraphMemory, extract_triples
from services.operit_toolpkg import ToolPkgError, ToolPkgRegistry


def test_toolpkg_list_and_run_real_node():
    reg = ToolPkgRegistry()
    ids = {p["toolpkg_id"] for p in reg.list()}
    assert {"operit_text_stats", "operit_task_planner"} <= ids
    out = reg.run("operit_text_stats", {"text": "你好世界 你好世界\n第二行"})
    assert out["result"]["chars"] == len("你好世界 你好世界\n第二行")
    assert out["result"]["lines"] == 2
    assert out["result"]["top"]
    plan = reg.run("operit_task_planner", {"goal": "整理下载目录"})["result"]
    assert len(plan["steps"]) == 4
    assert plan["goal"] == "整理下载目录"


def test_toolpkg_sandbox_blocks_process_and_errors(tmp_path: Path):
    (tmp_path / "escape.json").write_text(
        '{"toolpkg_id":"escape","display_name":"bad","main":"escape.js","permissions":[]}',
        encoding="utf-8",
    )
    (tmp_path / "escape.js").write_text(
        "function main(args){ return typeof process === 'undefined' ? 'sandboxed' : 'LEAK'; }",
        encoding="utf-8",
    )
    reg = ToolPkgRegistry(dirs=(tmp_path,))
    assert reg.run("escape")["result"] == "sandboxed"
    try:
        reg.run("missing_pkg")
        raise AssertionError("expected ToolPkgError")
    except ToolPkgError:
        pass


def test_graph_memory_extract_and_user_isolation(tmp_path: Path):
    triples = extract_triples("小明喜欢蓝莓。小明的老师是王老师。")
    assert ("小明", "喜欢", "蓝莓") in triples
    assert ("小明", "老师", "王老师") in triples
    memory = GraphMemory(tmp_path / "graph.db")
    added = memory.add_text(1, "小明喜欢蓝莓。小明的老师是王老师。")
    assert added["triples"] >= 2
    memory.add_text(2, "小红住在昆明。")
    hits = memory.search(1, "小明", hops=2)
    assert any(h["dst"] == "蓝莓" for h in hits)
    assert any(h["dst"] == "王老师" for h in hits)
    assert all(h["dst"] != "昆明" for h in hits)
    assert memory.stats(1)["edges"] >= 2
    assert memory.stats(2)["edges"] == 1
    removed = memory.delete_user(1)
    assert removed["nodes"] >= 3
    assert memory.search(1, "小明") == []
    assert memory.stats(2)["edges"] == 1


def test_graph_cache_rebuilds_after_external_write(tmp_path: Path):
    mem = GraphMemory(tmp_path / "g.db")
    mem.add_text(1, "小明喜欢蓝莓。")
    raw = sqlite3.connect(str(tmp_path / "g.db"))
    raw.execute("INSERT INTO nodes(user_id,name,kind,updated_at) VALUES(1,'外部人','entity',0)")
    raw.execute("INSERT INTO edges(user_id,src,rel,dst,weight,updated_at) VALUES(1,'小明','认识','外部人',1,0)")
    raw.commit()
    raw.close()
    hits = mem.search(1, "外部人")
    assert any(h["dst"] == "外部人" for h in hits)
    mem.add_text(2, "小红住在昆明。")
    assert all(h["dst"] != "外部人" for h in mem.search(2, "外部人"))
    assert mem.delete_user(1)["edges"] >= 1
    assert mem.search(1, "小明") == []


class _FakeClient:
    def __init__(self, events=None, fail=False):
        self.events = events or []
        self.fail = fail
        self.cancelled = None

    def submit_task(self, session_id, text):
        if self.fail:
            raise RuntimeError("engine unreachable")
        return {"task_id": session_id}

    def stream_events(self, session_id):
        if self.fail:
            raise RuntimeError("engine unreachable")
        yield from self.events


def test_heavy_route_dsh_done_and_fallback():
    assert is_heavy_task("整理下载目录里的文件")
    assert is_heavy_task("写一个脚本列出最大文件")
    assert not is_heavy_task("打开应用设置")
    assert route_task_detail({"text": "工程制图 判分"})["provider"] == "native"

    client = _FakeClient([
        {"type": "tool", "payload": {"tool": "fs.scan"}},
        {"type": "delta", "payload": {"text": "正在扫描"}},
        {"type": "done", "payload": {"text": "最大文件是 report.pdf"}},
    ])
    ok = execute_heavy_task(client, "s1", "列出下载目录最大文件")
    assert ok["provider"] == "dsh_engine" and ok["ok"]
    assert "report.pdf" in ok["text"]

    approval = _FakeClient([
        {"type": "approval", "payload": {"approval_id": "ap_1"}},
    ])
    wait = execute_heavy_task(approval, "s2", "整理下载目录")
    assert wait["detail"]["status"] == "approval"
    assert wait["detail"]["approval_id"] == "ap_1"

    degraded = execute_heavy_task(_FakeClient(fail=True), "s3", "写脚本")
    assert degraded["provider"] == "degraded" and not degraded["ok"]
    assert "降级" in degraded["text"]

    cloud = execute_heavy_task(_FakeClient(fail=True), "s4", "写脚本", cloud_fallback=lambda t: f"云端处理:{t}")
    assert cloud["provider"] == "cloud_fallback" and cloud["ok"]
    assert "云端处理" in cloud["text"]
