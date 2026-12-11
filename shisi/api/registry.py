from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI

from ..affinity.enhancer import (
    MIRROR_REASON_POINTS,
    MIRROR_REASON_SHISI,
    AffinityEnhancer,
    default_db_path,
)
from ..affinity.mapper import AffinityMapper
from ..character.manager import CharacterManager
from ..character.store import CharacterStore
from ..emotion_stage.stage_engine import EmotionStageEngine
from ..memory.favorite_manager import FavoriteManager
from ..memory.forward_manager import ForwardManager
from ..migrations import run_migrations
from ..vital_signs.vital_engine import VitalSignsEngine, get_vital_engine
from . import emotion_stage_routes

logger = logging.getLogger("shisi.api.registry")
class AiyuRegistry:
    character_manager: CharacterManager | None = None
    affinity_enhancer: AffinityEnhancer | None = None
    affinity_mapper: AffinityMapper | None = None
    stage_engine: EmotionStageEngine | None = None
    favorite_manager: FavoriteManager | None = None
    forward_manager: ForwardManager | None = None
    vital_engine: VitalSignsEngine | None = None
def migrate_affinity_mirror_reason(db_path: str | Path | None = None) -> int:
    path = Path(db_path) if db_path else default_db_path()
    try:
        with closing(sqlite3.connect(str(path))) as conn, conn:
            n = conn.execute(
                "UPDATE affinity_records SET reason = ? WHERE reason = ?",
                (MIRROR_REASON_SHISI, MIRROR_REASON_POINTS),
            ).rowcount
    except Exception as e:  # noqa: BLE001
        logger.warning("好感度刻度标记迁移跳过（affinity_records 不可用）: %s", e)
        return 0
    if n:
        logger.info(
            "好感度刻度标记迁移: %d 行 %s → %s", n, MIRROR_REASON_POINTS, MIRROR_REASON_SHISI
        )
    else:
        logger.info("好感度刻度标记迁移: 无 %s 存量行，跳过", MIRROR_REASON_POINTS)
    return n
def setup_shisi(
    app: FastAPI | None = None,
    run_migrate: bool = True,
    db_path: str | Path | None = None,
    memory_service=None,
) -> AiyuRegistry:
    reg = AiyuRegistry()
    if run_migrate:
        run_migrations(db_path)
    migrate_affinity_mirror_reason(db_path)
    store = CharacterStore(db_path) if db_path else CharacterStore()
    reg.character_manager = CharacterManager(store=store)
    reg.character_manager.initialize()
    reg.affinity_enhancer = AffinityEnhancer(db_path=db_path) if db_path else AffinityEnhancer()
    reg.stage_engine = EmotionStageEngine(db_path=db_path) if db_path else EmotionStageEngine()
    reg.affinity_mapper = AffinityMapper(
        enhancer=reg.affinity_enhancer,
        stage_engine=reg.stage_engine,
    )
    if memory_service is not None:
        reg.favorite_manager = memory_service.favorite_manager
        reg.forward_manager = memory_service.forward_manager
    else:
        reg.favorite_manager = FavoriteManager()
        reg.forward_manager = ForwardManager()
    reg.vital_engine = get_vital_engine(db_path)
    if app is not None:
        _mount_routes(app, reg)
    logger.info("十四模块初始化完成")
    return reg
def _mount_routes(app: FastAPI, reg: AiyuRegistry) -> None:
    emotion_stage_routes.set_engine(reg.stage_engine)  # type: ignore
    from fastapi import Security

    from api.auth import verify_api_key_dep
    _auth_deps = [Security(verify_api_key_dep)]
    app.include_router(emotion_stage_routes.router, dependencies=_auth_deps)
    logger.info("十四API路由挂载完成")
