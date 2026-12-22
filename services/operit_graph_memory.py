"""Operit 图谱记忆：按 user_id 隔离的 SQLite 图谱，邻接表进程内缓存、内存 BFS。"""
from __future__ import annotations

import heapq
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "operit_graph.db"
_PAT = (
    ("的", re.compile(r"([一-鿿A-Za-z0-9_]{1,12})的([一-鿿A-Za-z0-9_]{1,10})是([一-鿿A-Za-z0-9_]{1,20})")),
    ("喜欢", re.compile(r"([一-鿿A-Za-z0-9_]{1,12})(?:喜欢|爱|讨厌)([一-鿿A-Za-z0-9_]{1,20})")),
    ("住在", re.compile(r"([一-鿿A-Za-z0-9_]{1,12})(?:住在|来自|在)([一-鿿A-Za-z0-9_]{1,20})")),
    ("是", re.compile(r"([一-鿿A-Za-z0-9_]{1,12})(?:是|为|叫)([一-鿿A-Za-z0-9_]{1,20})")),
    ("is", re.compile(r"\b([A-Za-z][A-Za-z0-9_ ]{0,20})\s+is\s+([A-Za-z][A-Za-z0-9_ ]{0,24})\b")),
)
_STOP = frozenset({"我", "你", "他", "她", "它", "这", "那", "这个", "那个", "今天", "现在", "什么", "怎么", "然后", "因为", "所以"})
_CLEAN = re.compile(r"[\s，。！？,.!?；;：:\"'“”]+")
_SPLIT = re.compile(r"[\n。！？!?；;]")


def _clean(t: str) -> str:
    return _CLEAN.sub("", t or "")


def extract_triples(text: str) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for line in _SPLIT.split(text or ""):
        for rel, pat in _PAT:
            for m in pat.finditer(line):
                if rel == "的":
                    s, r, d = _clean(m[1]), _clean(m[2]), _clean(m[3])
                    r = r or rel
                else:
                    s, d, r = _clean(m[1]), _clean(m[2]), rel
                if s and d and s not in _STOP and d not in _STOP and s != d and (s, r, d) not in seen:
                    seen.add((s, r, d))
                    out.append((s, r, d))
    return out


class GraphMemory:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._local = threading.local()
        self._cache: dict[int, dict[str, Any]] = {}
        self._schema()

    def _connect(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None or getattr(self._local, "pid", None) != os.getpid():
            c = sqlite3.connect(str(self.db_path), timeout=10)
            c.row_factory = sqlite3.Row
            for p in ("journal_mode=WAL", "busy_timeout=10000", "foreign_keys=ON"):
                c.execute("PRAGMA " + p)
            self._local.c = c
            self._local.pid = os.getpid()
        return c

    def _schema(self) -> None:
        with self._connect() as c:
            c.executescript(
                "CREATE TABLE IF NOT EXISTS nodes(user_id INTEGER NOT NULL,name TEXT NOT NULL,kind TEXT NOT NULL DEFAULT 'entity',updated_at REAL NOT NULL,PRIMARY KEY(user_id,name));"
                "CREATE TABLE IF NOT EXISTS edges(user_id INTEGER NOT NULL,src TEXT NOT NULL,rel TEXT NOT NULL,dst TEXT NOT NULL,weight REAL NOT NULL DEFAULT 1,updated_at REAL NOT NULL,PRIMARY KEY(user_id,src,rel,dst));"
                "CREATE TABLE IF NOT EXISTS episodes(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER NOT NULL,text TEXT NOT NULL,created_at REAL NOT NULL);"
                "CREATE INDEX IF NOT EXISTS idx_edges_user_src ON edges(user_id,src);CREATE INDEX IF NOT EXISTS idx_edges_user_dst ON edges(user_id,dst);CREATE INDEX IF NOT EXISTS idx_episodes_user ON episodes(user_id,created_at);"
            )

    def _load(self, uid: int) -> dict[str, Any]:
        c = self._connect()
        ver = c.execute("PRAGMA data_version").fetchone()[0]
        e = self._cache.get(uid)
        if e is not None and e["ver"] == ver:
            return e
        nodes = {r["name"] for r in c.execute("SELECT name FROM nodes WHERE user_id=?", (uid,))}
        edges: dict[tuple[str, str, str], float] = {}
        out: dict[str, list[tuple[str, str, float]]] = {}
        inn: dict[str, list[tuple[str, str, float]]] = {}
        for r in c.execute("SELECT src,rel,dst,weight FROM edges WHERE user_id=?", (uid,)):
            s, rel, d, w = r["src"], r["rel"], r["dst"], r["weight"]
            edges[(s, rel, d)] = w
            out.setdefault(s, []).append((rel, d, w))
            inn.setdefault(d, []).append((s, rel, w))
        e = {"nodes": nodes, "edges": edges, "out": out, "inn": inn, "ver": ver}
        self._cache[uid] = e
        return e

    def add_text(self, user_id: int, text: str) -> dict[str, Any]:
        triples = extract_triples(text)
        now = time.time()
        uid = int(user_id)
        with self._lock, self._connect() as c:
            eid = c.execute("INSERT INTO episodes(user_id,text,created_at) VALUES(?,?,?)", (uid, text, now)).lastrowid
            for s, r, d in triples:
                for n in (s, d):
                    c.execute("INSERT INTO nodes(user_id,name,updated_at) VALUES(?,?,?) ON CONFLICT(user_id,name) DO UPDATE SET updated_at=excluded.updated_at", (uid, n, now))
                c.execute("INSERT INTO edges(user_id,src,rel,dst,weight,updated_at) VALUES(?,?,?,?,1,?) ON CONFLICT(user_id,src,rel,dst) DO UPDATE SET weight=weight+1,updated_at=excluded.updated_at", (uid, s, r, d, now))
        e = self._cache.get(uid)
        if e is not None:
            e["nodes"].update(x for x, _, _ in triples)
            e["nodes"].update(x for _, _, x in triples)
            for s, r, d in triples:
                k = (s, r, d)
                w = e["edges"].get(k, 0) + 1
                e["edges"][k] = w
                out_list = e["out"].setdefault(s, [])
                for i, (er, ed, _ew) in enumerate(out_list):
                    if er == r and ed == d:
                        out_list[i] = (r, d, w)
                        break
                else:
                    out_list.append((r, d, w))
                in_list = e["inn"].setdefault(d, [])
                for i, (es, er, _ew) in enumerate(in_list):
                    if es == s and er == r:
                        in_list[i] = (s, r, w)
                        break
                else:
                    in_list.append((s, r, w))
            e["ver"] = self._connect().execute("PRAGMA data_version").fetchone()[0]
            e.pop("results", None)
        return {"user_id": uid, "triples": len(triples), "episode_id": eid}

    def search(self, user_id: int, query: str, hops: int = 2, limit: int = 20) -> list[dict[str, Any]]:
        q = _clean(query)
        if not q:
            return []
        uid = int(user_id)
        with self._lock:
            e = self._load(uid)
            rk = (q, max(1, hops), limit)
            hit = e.get("results", {}).get(rk)
            if hit is not None:
                return [dict(x) for x in hit]
            seeds = [n for n in e["nodes"] if q in n or n in q][:8]
            if not seeds:
                rows = heapq.nsmallest(
                    limit, ((k, w) for k, w in e["edges"].items() if q in k[0] or q in k[2] or q in k[1]),
                    key=lambda kv: (-kv[1], kv[0]),
                )
                res = [{"src": k[0], "rel": k[1], "dst": k[2], "weight": w} for k, w in rows]
                e.setdefault("results", {})[rk] = res
                return [dict(x) for x in res]
            visited, frontier, collected = set(seeds), set(seeds), {}
            for _ in range(rk[1]):
                if not frontier:
                    break
                nf: set[str] = set()
                for node in frontier:
                    for r, d, w in e["out"].get(node, ()):
                        collected[(node, r, d)] = w
                        if d not in visited:
                            visited.add(d)
                            nf.add(d)
                    for s, r, w in e["inn"].get(node, ()):
                        collected[(s, r, node)] = w
                        if s not in visited:
                            visited.add(s)
                            nf.add(s)
                frontier = nf
            ranked = heapq.nsmallest(
                limit, collected.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1], kv[0][2])
            )
            res = [{"src": k[0], "rel": k[1], "dst": k[2], "weight": w} for k, w in ranked]
            cache = e.setdefault("results", {})
            if len(cache) >= 64:
                cache.clear()
            cache[rk] = res
            return [dict(x) for x in res]

    def stats(self, user_id: int) -> dict[str, int]:
        uid = int(user_id)
        with self._connect() as c:
            n = c.execute("SELECT COUNT(*) AS c FROM nodes WHERE user_id=?", (uid,)).fetchone()["c"]
            e = c.execute("SELECT COUNT(*) AS c FROM edges WHERE user_id=?", (uid,)).fetchone()["c"]
            ep = c.execute("SELECT COUNT(*) AS c FROM episodes WHERE user_id=?", (uid,)).fetchone()["c"]
        return {"user_id": uid, "nodes": int(n), "edges": int(e), "episodes": int(ep)}

    def delete_user(self, user_id: int) -> dict[str, int]:
        uid = int(user_id)
        with self._lock, self._connect() as c:
            n = c.execute("DELETE FROM nodes WHERE user_id=?", (uid,)).rowcount
            e = c.execute("DELETE FROM edges WHERE user_id=?", (uid,)).rowcount
            ep = c.execute("DELETE FROM episodes WHERE user_id=?", (uid,)).rowcount
        self._cache.pop(uid, None)
        return {"nodes": n, "edges": e, "episodes": ep}


_default: GraphMemory | None = None
_default_lock = threading.Lock()


def default_memory() -> GraphMemory:
    global _default
    with _default_lock:
        if _default is None:
            _default = GraphMemory()
        return _default
