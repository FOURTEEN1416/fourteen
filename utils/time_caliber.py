from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from utils.project_paths import project_path
from utils.runtime_env import is_production

logger = logging.getLogger("utils.time_caliber")
MIGRATION_NAME = "time_caliber_utc_v1"
__all__ = ["MIGRATION_NAME", "ensure_time_caliber_migrated"]
def _has_migration_marker(db_path: Path) -> bool:
    if not db_path.exists():
        return True
    try:
        conn = sqlite3.connect(str(db_path), timeout=5)
    except sqlite3.Error:
        return False
    try:
        row = conn.execute(
            "SELECT 1 FROM time_caliber_migrations WHERE migration = ?",
            (MIGRATION_NAME,),
        ).fetchone()
        return row is not None
    except sqlite3.Error:
        return False
    finally:
        conn.close()
def ensure_time_caliber_migrated(
    sqlite_db: Path | str | None = None,
    agent_plane_db: Path | str | None = None,
) -> bool:
    sqlite_path = (
        Path(sqlite_db) if sqlite_db else Path(project_path("data", "sqlite.db"))
    )
    plane_path = (
        Path(agent_plane_db)
        if agent_plane_db
        else Path(project_path("data", "agent_plane.db"))
    )
    missing = [
        str(p)
        for p in (sqlite_path, plane_path)
        if not _has_migration_marker(p)
    ]
    if not missing:
        return True
    detail = f"时间口径 UTC 迁移未完成（缺标记: {', '.join(missing)}）"
    if is_production():
        logger.critical(
            "%s —— 生产环境拒绝启动；请先在停机窗口执行 "
            "scripts/migrate_time_columns_to_utc.py --apply",
            detail,
        )
        raise RuntimeError(
            f"{detail}；生产环境必须先执行 scripts/migrate_time_columns_to_utc.py --apply"
        )
    logger.critical(
        "%s —— 开发环境放行继续启动；旧北京墙钟行会被当 UTC 读取"
        "（提醒可能延后 8 小时），上线前必须完成迁移",
        detail,
    )
    return False
