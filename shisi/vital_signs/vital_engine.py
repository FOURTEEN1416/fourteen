from __future__ import annotations

import logging
import random
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from ..affinity.enhancer import default_db_path
from ..config import get_config
from ..core.conversation_turn import isolation_key
from .emotion_mapping import EMOTION_VITAL_MAP

logger = logging.getLogger("shisi.vital_signs.vital_engine")
DEFAULT_READING_NOTE = "示意值，非真实生理信号"
_EMOTION_CALM = "平静"
@dataclass
class VitalSignsState:
    heart_rate: float
    temperature: float
    breath_rate: float
    last_emotion: str
    is_default: bool = False
def vital_state_key(session_key: str = "", character_id: str = "") -> str:
    sid = str(session_key or "").strip()
    cid = str(character_id or "").strip()
    if not cid:
        cid = _character_id_for_session(sid) if sid else ""
    if not sid:
        return cid
    if not cid:
        return ""
    return isolation_key(sid, cid)
def _character_id_for_session(session_key: str) -> str:
    try:
        from api.deps import deps
        gf = getattr(deps, "gf", None)
    except Exception as e:  # noqa: BLE001
        logger.debug("生理状态键解析取用户管理器失败（回落内置）: %s", e)
        gf = None
    from utils.character_resolver import BUILTIN_CHARACTER_ID, is_builtin, resolve_character_id
    cid = resolve_character_id(session_key, gf)
    if is_builtin(cid):
        from utils.session_key import character_suffix_of
        cid = character_suffix_of(session_key) or BUILTIN_CHARACTER_ID
    return cid
class VitalSignsEngine:
    def __init__(self, db_path: Path | str | None = None):
        vs = get_config("vital_signs") or {}
        hr = vs.get("heart_rate", {})
        self._hr_default = hr.get("default", 72.0)
        self._hr_min = hr.get("min", 60.0)
        self._hr_max = hr.get("max", 120.0)
        temp = vs.get("temperature", {})
        self._temp_default = temp.get("default", 36.5)
        self._temp_min = temp.get("min", 36.0)
        self._temp_max = temp.get("max", 37.5)
        br = vs.get("breath_rate", {})
        self._br_default = br.get("default", 16.0)
        self._br_min = br.get("min", 12.0)
        self._br_max = br.get("max", 25.0)
        self._smoothing = vs.get("smoothing_factor", 0.3)
        self._noise_hr = hr.get("noise_amplitude", 2)
        self._noise_temp = temp.get("noise_amplitude", 0.1)
        self._noise_br = br.get("noise_amplitude", 1)
        self._states: dict[str, VitalSignsState] = {}
        self._db_path = Path(db_path) if db_path else Path(default_db_path())
    def update_on_emotion(self, character_id: str, emotion: str) -> VitalSignsState:
        mapping = EMOTION_VITAL_MAP.get(emotion, EMOTION_VITAL_MAP.get(_EMOTION_CALM, {}))
        target_hr = self._hr_default + mapping.get("heart_rate_delta", 0)
        target_temp = self._temp_default + mapping.get("temperature_delta", 0)
        target_br = self._br_default + mapping.get("breath_rate_delta", 0)
        current = self._lookup(character_id)
        if current and not current.is_default:
            s = self._smoothing
            new_hr = current.heart_rate * (1 - s) + target_hr * s
            new_temp = current.temperature * (1 - s) + target_temp * s
            new_br = current.breath_rate * (1 - s) + target_br * s
        else:
            new_hr = target_hr
            new_temp = target_temp
            new_br = target_br
        new_hr = self._clamp(new_hr, self._hr_min, self._hr_max)
        new_temp = self._clamp(new_temp, self._temp_min, self._temp_max)
        new_br = self._clamp(new_br, self._br_min, self._br_max)
        state = VitalSignsState(
            heart_rate=round(new_hr, 1),
            temperature=round(new_temp, 1),
            breath_rate=round(new_br, 1),
            last_emotion=emotion,
        )
        self._states[character_id] = state
        self._persist(character_id, state)
        return state
    def tick(self, character_id: str) -> VitalSignsState:
        current = self._lookup(character_id)
        if not current or current.is_default:
            return self._default_state(character_id)
        noise_hr = random.gauss(0, self._noise_hr)
        noise_temp = random.gauss(0, self._noise_temp)
        noise_br = random.gauss(0, self._noise_br)
        decay = 0.05
        new_hr = current.heart_rate * (1 - decay) + self._hr_default * decay + noise_hr
        new_temp = current.temperature * (1 - decay) + self._temp_default * decay + noise_temp
        new_br = current.breath_rate * (1 - decay) + self._br_default * decay + noise_br
        state = VitalSignsState(
            heart_rate=round(self._clamp(new_hr, self._hr_min, self._hr_max), 1),
            temperature=round(self._clamp(new_temp, self._temp_min, self._temp_max), 1),
            breath_rate=round(self._clamp(new_br, self._br_min, self._br_max), 1),
            last_emotion=current.last_emotion,
        )
        self._states[character_id] = state
        self._persist(character_id, state)
        return state
    def _lookup(self, character_id: str) -> VitalSignsState | None:
        key = str(character_id or "")
        if not key:
            return None
        state = self._states.get(key)
        if state is not None:
            return state
        state = self._read_from_db(key)
        if state is not None:
            self._states[key] = state
        return state
    def current_or_none(self, character_id: str) -> VitalSignsState | None:
        state = self._lookup(character_id)
        return None if state is None or state.is_default else state
    def get_current(self, character_id: str) -> VitalSignsState:
        state = self._lookup(character_id)
        if state is not None:
            return state
        return self._default_state(character_id)
    def format_wechat_message(self, character_id: str) -> str:
        state = self.get_current(character_id)
        text = (
            f"❤️ 心率：{state.heart_rate}bpm | 🌡️ 体温：{state.temperature}℃ | "
            f"💨 呼吸：{state.breath_rate}次/分"
        )
        if state.is_default:
            text = f"{text}（{DEFAULT_READING_NOTE}）"
        return text
    def _default_state(self, character_id: str) -> VitalSignsState:
        return VitalSignsState(
            self._hr_default, self._temp_default, self._br_default, _EMOTION_CALM, is_default=True
        )
    def _persist(self, character_id: str, state: VitalSignsState) -> None:
        try:
            with closing(sqlite3.connect(str(self._db_path))) as conn, conn:
                conn.execute(
                    "INSERT INTO vital_signs_state "
                    "(character_id, heart_rate, temperature, breath_rate, last_emotion, updated_at) "
                    "VALUES (?,?,?,?,?,datetime('now')) "
                    "ON CONFLICT(character_id) DO UPDATE SET "
                    "heart_rate=excluded.heart_rate, temperature=excluded.temperature, "
                    "breath_rate=excluded.breath_rate, last_emotion=excluded.last_emotion, "
                    "updated_at=excluded.updated_at",
                    (
                        str(character_id),
                        float(state.heart_rate),
                        float(state.temperature),
                        float(state.breath_rate),
                        str(state.last_emotion),
                    ),
                )
        except Exception as e:  # noqa: BLE001
            logger.debug("生理读数落库跳过（库不可用）key=%s: %s", character_id, e)
    def _read_from_db(self, character_id: str) -> VitalSignsState | None:
        try:
            with closing(sqlite3.connect(str(self._db_path))) as conn, conn:
                row = conn.execute(
                    "SELECT heart_rate, temperature, breath_rate, last_emotion "
                    "FROM vital_signs_state WHERE character_id=?",
                    (str(character_id),),
                ).fetchone()
        except Exception as e:  # noqa: BLE001
            logger.debug("生理读数读库跳过 key=%s: %s", character_id, e)
            return None
        if not row:
            return None
        return VitalSignsState(
            heart_rate=float(row[0]),
            temperature=float(row[1]),
            breath_rate=float(row[2]),
            last_emotion=str(row[3] or _EMOTION_CALM),
        )
    @staticmethod
    def _clamp(v: float, lo: float, hi: float) -> float:
        return max(lo, min(hi, v))
_instances: dict[str, VitalSignsEngine] = {}
def get_vital_engine(db_path: Path | str | None = None) -> VitalSignsEngine:
    resolved = str(Path(db_path) if db_path else Path(default_db_path()))
    eng = _instances.get(resolved)
    if eng is None:
        eng = _instances[resolved] = VitalSignsEngine(db_path=resolved)
    return eng
