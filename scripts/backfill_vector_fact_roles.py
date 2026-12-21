r"""存量向量事实角色元数据回填（运维手动执行，幂等可重复跑）。

背景：早期 ``user_facts`` 向量只写 ``user_key``，缺 ``character_id``；本脚本按结构化
``user_facts`` 的角色回填到向量元数据。角色为空的事实保留空值兼容可见，不串角色。

用法（仓库根目录）：
    .\.venv-verify\Scripts\python.exe scripts\backfill_vector_fact_roles.py
可选环境变量：
    AI_GF_SQLITE_DB  结构化记忆 DB 路径（默认 data/sqlite.db）
    AI_GF_CHROMA_DIR 向量库路径（默认 data/chroma_db）

退出码：0 完成（含向量集合缺失跳过）；1 执行异常。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def main() -> int:
    from shisi.memory.legacy.vector_role_migration import run_backfill

    sqlite_db = os.environ.get("AI_GF_SQLITE_DB") or None
    chroma_dir = os.environ.get("AI_GF_CHROMA_DIR") or None
    try:
        receipt = run_backfill(sqlite_db_path=sqlite_db, chroma_path=chroma_dir)
    except Exception as exc:  # noqa: BLE001
        print(f"[backfill] 执行失败: {exc}")
        return 1
    print("[backfill] 完成:", receipt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
