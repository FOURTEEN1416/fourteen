"""App BFF 本地 SQLite 连接复用工具（性能优化，v190）。

背景
----
旧实现每个读写操作都 `sqlite3.connect(...)` + `PRAGMA journal_mode=WAL` +
用完 `close()`。微基准（workspace/v190/_micro_conn.py）测得：

* 每次新建连接 + WAL pragma + 查询 + 关闭 ≈ 5.6 ms；
* 复用线程本地连接 + 查询 ≈ 0.1 ms（约 59x）。

这里把连接按「线程 × 库文件」做线程本地复用；schema 仍由各 store 的
`_ensure()` 跑一次（WAL 模式在首次建表时落库头，之后不再每连接重复设）。

语义不变性
----------
* 复用连接在每次操作结束后 `commit()`，异常 `rollback()`，不在两次操作之间
  持有开放事务，因此不会读到别的线程未提交的旧快照。
* `check_same_thread=False`：线程本地池在新线程上会再建一条独立连接，避免
  跨线程共享同一条句柄；WAL 下多连接并发读写由 sqlite 串行化。
* 进程退出时连接随进程释放，无额外关闭契约。
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_local = threading.local()


def _pool() -> dict[str, sqlite3.Connection]:
    pool = getattr(_local, "_pool", None)
    if pool is None:
        pool = {}
        _local._pool = pool
    return pool


@contextmanager
def pooled(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    """取出当前线程复用的连接；退出时提交，异常回滚，不关闭连接。"""
    key = str(Path(db_path).resolve())
    conn = _pool().get(key)
    if conn is None:
        conn = sqlite3.connect(key, timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        _pool()[key] = conn
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
