from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from my_character.emotion_engine import AffinityLevel, EmotionEngine
from shisi.affinity import scale as affinity_scale
from utils import affinity_state, session_key
from utils.inbound_context import bind_message_id
from utils.project_paths import resolve_project_path

logger = logging.getLogger("user_scheduler")
_LLM_CFG_CACHE_TTL = 30.0
_BINDING_REFRESH_SECONDS = 30.0
@dataclass
class UserInstance:
    user_id: str
    nickname: str = ""
    character_card_id: str = "default"
    session_id: str = ""
    emotion_engine: EmotionEngine | None = None
    emotion_engines: dict[str, EmotionEngine] = field(default_factory=dict)
    total_chats: int = 0
    created_at: float = field(default_factory=time.time)
    last_active: float = field(default_factory=time.time)
    is_active: bool = True
    @property
    def affinity_level(self) -> int:
        if self.emotion_engine:
            return self.emotion_engine.state.affinity
        return 0
    @property
    def affinity_name(self) -> str:
        return AffinityLevel.get_name(self.affinity_level)
    @property
    def primary_emotion(self) -> str:
        if self.emotion_engine:
            return self.emotion_engine.state.primary_emotion.value
        return "平常"
class UserManager:
    def __init__(self, orchestrator):
        self._orch = orchestrator
        self._users: dict[str, UserInstance] = {}
        self._bindings: dict[str, dict] = {}
        self._users_lock = threading.Lock()
        self._bindings_lock = asyncio.Lock()
        self._binding_refresh_lock = threading.Lock()
        self._last_binding_refresh = 0.0
        self._engine_template = None
        if hasattr(orchestrator, "components") and "emotion" in orchestrator.components:
            self._engine_template = orchestrator.components["emotion"]
    def _create_user_engine(self) -> EmotionEngine:
        if self._engine_template:
            return EmotionEngine(
                llm_gateway=getattr(self._engine_template, "_llm", None),
                use_llm=getattr(self._engine_template, "_classifier", None) is not None,
                classifier_mode=getattr(self._engine_template, "_classifier_mode", "rule"),
            )
        return EmotionEngine()
    def _get_character_engine(self, instance: UserInstance, character_id: str) -> EmotionEngine:
        engine = instance.emotion_engines.get(character_id)
        if engine is None:
            engine = self._create_user_engine()
            self._restore_affinity(instance.user_id, character_id, engine)
        instance.emotion_engine = engine
        instance.emotion_engines.pop(character_id, None)
        instance.emotion_engines[character_id] = engine
        self._evict_stale_engines(instance, keep=character_id)
        return engine
    @staticmethod
    def _restore_affinity(user_id: str, character_id: str, engine: EmotionEngine) -> None:
        try:
            points = affinity_state.load_points(user_id, character_id)
            if points <= 0:
                return
            level = affinity_scale.points_to_level(points)
            state = getattr(engine, "state", None) or getattr(engine, "_state", None)
            if state is None:
                return
            state.affection_points = points
            state.affinity = level
            logger.debug(
                "恢复亲密度 %s/%s → points=%.1f level=%d",
                user_id, character_id, points, level,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("恢复亲密度失败 %s/%s: %s", user_id, character_id, e)
    def apply_time_decay_all(self, hours: float) -> int:
        with self._users_lock:
            instances = list(self._users.values())
        applied = 0
        for inst in instances:
            for engine in list(inst.emotion_engines.values()):
                try:
                    engine.apply_time_decay(hours)
                    applied += 1
                except Exception as e:  # noqa: BLE001
                    logger.debug("用户 %s 情绪引擎时间衰减失败: %s", inst.user_id, e)
        return applied
    @staticmethod
    def _persist_affinity(user_id: str, character_id: str, engine: EmotionEngine) -> None:
        try:
            state = getattr(engine, "state", None) or getattr(engine, "_state", None)
            if state is None:
                return
            points = float(getattr(state, "affection_points", 0.0) or 0.0)
            affinity_state.save_points(user_id, character_id, points)
            try:
                from shisi.affinity import scale as affinity_scale
                from shisi.affinity.enhancer import (
                    MIRROR_REASON_SHISI,
                    affinity_key,
                    default_db_path,
                )
                key = affinity_key(character_id, user_id)
                shisi_val = affinity_scale.points_to_shisi(points)
                with closing(sqlite3.connect(str(default_db_path()))) as conn, conn:
                    conn.execute(
                        "INSERT INTO affinity_records "
                        "(character_id, old_value, new_value, delta, reason, source) "
                        "VALUES (?,?,?,?,?,?)",
                        (
                            key,
                            0.0,
                            shisi_val,
                            0.0,
                            MIRROR_REASON_SHISI,
                            "emotion",
                        ),
                    )
            except Exception as e:  # noqa: BLE001
                logger.debug("好感度审计镜像写入失败（点存已成功）: %s", e)
        except Exception as e:  # noqa: BLE001
            logger.debug("持久化亲密度失败 %s/%s: %s", user_id, character_id, e)
    _MAX_ENGINES_PER_USER = 8
    def _evict_stale_engines(self, instance: UserInstance, keep: str) -> None:
        while len(instance.emotion_engines) > self._MAX_ENGINES_PER_USER:
            victim = next((cid for cid in instance.emotion_engines if cid != keep), None)
            if victim is None:
                break
            stale = instance.emotion_engines.pop(victim)
            try:
                stale.close()
            except Exception as e:  # noqa: BLE001
                logger.debug("回收角色 %s 情绪引擎失败: %s", victim, e)
    async def process_message(
        self, user_id: str, text: str, message_type: str = "text",
        attachments: list | None = None,
        reply_sender=None,
        message_id: str = "",
        typing_sender=None,
    ) -> dict[str, Any]:
        with bind_message_id(message_id):
            return await self._process_message_inner(
                user_id, text, message_type, attachments, reply_sender, typing_sender
            )
    async def _get_user_llm_config(self, wxid: str) -> tuple[int | None, dict | None]:
        numeric_id = session_key.owner_of(wxid)
        if numeric_id is None:
            binding = self._bindings.get(wxid) or {}
            numeric_id = binding.get("user_id")
        if not numeric_id:
            return None, None
        cache = getattr(self, "_llm_cfg_cache", None)
        if cache is None:
            cache = self._llm_cfg_cache = {}
        now = time.time()
        hit = cache.get(int(numeric_id))
        if hit and now - hit[0] < _LLM_CFG_CACHE_TTL:
            return int(numeric_id), hit[1]
        from api.byok import load_user_llm_config
        from api.database import _async_session
        async with _async_session() as db:
            cfg = await load_user_llm_config(int(numeric_id), getattr(self, "_orch", None), db)
        prev = hit[1] if hit else None
        if cfg != prev:
            logger.info(
                "用户 %s 专属 LLM 配置%s", wxid,
                "已加载（BYOK 生效）" if cfg else "为空（使用全局 key）",
            )
        cache[int(numeric_id)] = (now, cfg)
        return int(numeric_id), cfg
    async def _process_message_inner(
        self, user_id: str, text: str, message_type: str = "text",
        attachments: list | None = None,
        reply_sender=None,
        typing_sender=None,
    ) -> dict[str, Any]:
        instance = self._get_or_create(user_id)
        session_id = instance.session_id
        character_id = instance.character_card_id
        emotion_engine = self._get_character_engine(instance, character_id)
        numeric_uid, user_llm_cfg = await self._get_user_llm_config(user_id)
        if numeric_uid is not None:
            from api.consent import consent_state_of
            from api.database import _async_session as _mk
            async with _mk() as _db:
                try:
                    _state = await consent_state_of(_db, int(numeric_uid))
                except Exception:  # noqa: BLE001
                    _state = "withdrawn"
            if _state in ("withdrawn", "outdated"):
                logger.info("账号同意状态=%s，微信入站已停发 uid=%s key=%s",
                            _state, numeric_uid, user_id)
                return {"reply": "", "consent_required": True,
                        "error": "CONSENT_REQUIRED"}
        delivery_kwargs = {"reply_sender": reply_sender} if reply_sender is not None else {}
        if typing_sender is not None:
            delivery_kwargs["typing_sender"] = typing_sender
        result = await self._orch.process_message(
            text,
            session_id,
            message_type,
            character_id=character_id,
            emotion_engine=emotion_engine,
            user_llm_config=user_llm_cfg,
            user_id=numeric_uid,
            attachments=attachments,
            **delivery_kwargs,
        )
        result["character_id"] = character_id
        instance.total_chats += 1
        instance.last_active = time.time()
        self._persist_affinity(user_id, character_id, emotion_engine)
        return result
    def _get_or_create(self, user_id: str) -> UserInstance:
        with self._users_lock:
            if user_id not in self._users:
                engine = self._create_user_engine()
                character_card_id = self._resolve_character_id(user_id)
                nickname = ""
                binding = self._bindings.get(user_id)
                if not binding:
                    _owner, peer = session_key.split_owner(user_id)
                    if peer and peer != user_id:
                        binding = self._bindings.get(peer) or self._bindings.get(user_id)
                if binding:
                    nickname = binding.get("nickname") or ""
                    if binding.get("character_card_id") and user_id in self._bindings:
                        character_card_id = binding.get("character_card_id")
                instance = UserInstance(
                    user_id=user_id,
                    nickname=nickname,
                    character_card_id=character_card_id,
                    session_id=user_id,
                    emotion_engine=engine,
                    emotion_engines={character_card_id: engine},
                )
                self._users[user_id] = instance
                logger.info("✨ 新用户接入: %s → 角色 %s (总用户数: %d)", user_id, character_card_id, len(self._users))
            return self._users[user_id]
    def _resolve_character_id(self, user_id: str) -> str:
        binding = self._bindings.get(user_id)
        if binding and binding.get("character_card_id"):
            return str(binding["character_card_id"])
        owner, peer = session_key.split_owner(user_id)
        if owner:
            peer_bind = self._bindings.get(peer)
            if peer_bind and peer_bind.get("character_card_id"):
                return str(peer_bind["character_card_id"])
            owner_bind = self._bindings.get(owner)
            if owner_bind and owner_bind.get("character_card_id"):
                return str(owner_bind["character_card_id"])
        return "default"
    def remove_user(self, user_id: str) -> bool:
        with self._users_lock:
            if user_id in self._users:
                instance = self._users.pop(user_id)
                for engine in set(instance.emotion_engines.values()):
                    try:  # noqa: BLE001
                        engine.close()
                    except Exception as e:  # noqa: BLE001
                        logger.warning("关闭用户 %s 情感引擎时出错: %s", user_id, e)
                logger.info("用户移除: %s", user_id)
                return True
            return False
    def reset_user(self, user_id: str) -> bool:
        with self._users_lock:
            if user_id not in self._users:
                return False
            instance = self._users[user_id]
            for engine in instance.emotion_engines.values():
                engine.reset()
            instance.total_chats = 0
            try:
                affinity_state.clear(user_id, instance.character_card_id)
            except Exception as e:  # noqa: BLE001
                logger.debug("清除亲密度持久化失败: %s", e)
            logger.info("用户重置: %s", user_id)
            return True
    def set_user_character(self, user_id: str, card_id: str) -> bool:
        with self._users_lock:
            instance = self._users.get(user_id)
            if instance is None:
                return False
            instance.character_card_id = card_id
            self._get_character_engine(instance, card_id)
        logger.info("用户 %s 角色卡 → %s", user_id, card_id)
        return True
    def get_user_character(self, user_id: str) -> str:
        instance = self._users.get(user_id)
        if instance is not None:
            return instance.character_card_id
        return self._resolve_character_id(str(user_id or ""))
    def get_all_users(self) -> list[dict[str, Any]]:
        return [
            {
                "user_id": u.user_id,
                "nickname": u.nickname,
                "character_card_id": u.character_card_id,
                "affinity_level": u.affinity_level,
                "affinity_name": u.affinity_name,
                "primary_emotion": u.primary_emotion,
                "total_chats": u.total_chats,
                "created_at": u.created_at,
                "last_active": u.last_active,
                "is_active": u.is_active,
            }
            for u in self._users.values()
        ]
    def get_user_info(self, user_id: str) -> dict[str, Any] | None:
        instance = self._users.get(user_id)
        if not instance:
            return None
        emotion_dict = instance.emotion_engine.state.to_dict() if instance.emotion_engine else {}
        return {
            "user_id": instance.user_id,
            "nickname": instance.nickname,
            "character_card_id": instance.character_card_id,
            "emotion": emotion_dict,
            "total_chats": instance.total_chats,
            "created_at": instance.created_at,
            "last_active": instance.last_active,
            "is_active": instance.is_active,
        }
    @property
    def active_user_count(self) -> int:
        return len(self._users)
    def get_bound_wxids(self) -> list[str]:
        return list(self._bindings.keys())
    async def load_bindings(self, bindings: list[dict]) -> None:
        async with self._bindings_lock:
            self._bindings.clear()
            for b in bindings:
                wxid = b.get("wxid", "")
                if wxid:
                    self._bindings[wxid] = b
            logger.info("已加载 %d 条绑定到缓存", len(self._bindings))
    async def upsert_binding(self, wxid: str, data: dict) -> None:
        async with self._bindings_lock:
            if wxid in self._bindings:
                self._bindings[wxid].update(data)
            else:
                self._bindings[wxid] = data
        with self._users_lock:
            if wxid in self._users:
                if "character_card_id" in data:
                    self._users[wxid].character_card_id = data["character_card_id"]
                    self._get_character_engine(self._users[wxid], data["character_card_id"])
                    logger.info("用户 %s 实时角色切换 → %s", wxid, data["character_card_id"])
                if "nickname" in data:
                    self._users[wxid].nickname = data["nickname"]
    async def remove_binding(self, wxid: str) -> None:
        async with self._bindings_lock:
            self._bindings.pop(wxid, None)
    @staticmethod
    def _resolve_users_db_path(db_path: str | Path | None = None) -> Path | None:
        if db_path is not None:
            return resolve_project_path(str(db_path))
        url = (
            os.environ.get("APP_DATABASE_URL", "").strip()
            or os.environ.get("DATABASE_URL", "").strip()
        )
        if not url:
            return resolve_project_path("data/users.db")
        for prefix in ("sqlite+aiosqlite:///", "sqlite:///"):
            if url.startswith(prefix):
                raw = url[len(prefix):].split("?")[0]
                if not raw or raw.startswith(":memory:"):
                    return None
                return resolve_project_path(raw)
        return None
    @staticmethod
    def _read_binding_rows(path: Path) -> tuple[dict[str, dict], bool]:
        rows: dict[str, dict] = {}
        with closing(sqlite3.connect(
            f"file:{path.as_posix()}?mode=ro", uri=True, timeout=2.0
        )) as conn:
            conn.execute("PRAGMA busy_timeout=2000")
            try:
                for wxid, uid, nickname, card in conn.execute(
                    "SELECT wxid, user_id, nickname, character_card_id "
                    "FROM wechat_bindings"
                ):
                    key = str(wxid or "").strip()
                    if not key:
                        continue
                    rows[key] = {
                        "wxid": key,
                        "user_id": uid,
                        "nickname": str(nickname or ""),
                        "character_card_id": str(card or "default"),
                    }
            except sqlite3.Error as e:  # noqa: BLE001
                logger.debug("绑定表回读失败: %s", e)
        return rows, True
    def refresh_bindings_from_db(
        self,
        *,
        db_path: str | Path | None = None,
        force: bool = False,
        min_interval_seconds: float = _BINDING_REFRESH_SECONDS,
    ) -> int:
        with self._binding_refresh_lock:
            now = time.monotonic()
            if not force and now - self._last_binding_refresh < min_interval_seconds:
                return 0
            self._last_binding_refresh = now
        path = self._resolve_users_db_path(db_path)
        if path is None or not path.exists():
            return 0
        try:
            rows, _ok = self._read_binding_rows(path)
        except Exception as e:  # noqa: BLE001
            logger.warning("绑定真源回灌失败（保留本进程缓存）: %s", e)
            return 0
        if not rows:
            return 0
        with self._users_lock:
            old = self._bindings
            touched = {
                k for k, v in rows.items()
                if str((old.get(k) or {}).get("character_card_id") or "")
                != str(v.get("character_card_id") or "")
            }
            self._bindings = rows
        for uid, inst in self._affected_instances(touched):
            resolved = self._resolve_character_id(uid)
            if resolved and resolved != inst.character_card_id:
                self.set_user_character(uid, resolved)
                logger.info("跨 worker 换卡生效: %s → %s", uid, resolved)
        return len(touched)
    def _affected_instances(self, touched_keys: set[str]) -> list[tuple[str, Any]]:
        if not touched_keys:
            return []
        with self._users_lock:
            return [
                (uid, inst) for uid, inst in self._users.items()
                if self._binding_keys_for_session(uid) & touched_keys
            ]
    @staticmethod
    def _binding_keys_for_session(uid: str) -> set[str]:
        keys = {uid}
        owner, peer = session_key.split_owner(uid)
        if peer:
            keys.add(peer)
        if owner:
            keys.add(owner)
        return keys
    def health_check(self) -> dict[str, Any]:
        return {
            "active_users": self.active_user_count,
            "users": list(self._users.keys()),
        }
