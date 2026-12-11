from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
SESSIONS_DIR = Path("data/wechat_sessions")
DEFAULT_MAX_AGE_HOURS = 24.0
PLANE_KIND = "proactive_voice"
PLANE_RECEIPT_TIMEOUT = 45.0
_TTS_LOCK = threading.Lock()
_TTS_MGR: Any = None
_TTS_CFG: dict | None = None
def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}
def _voice_cfg() -> dict:
    from observability.config_manager import ConfigManager
    cfg = ConfigManager(config_dir="config").config
    return cfg.voice.model_dump(by_alias=True)
def get_tts_manager() -> Any:
    global _TTS_MGR, _TTS_CFG
    with _TTS_LOCK:
        if _TTS_MGR is None:
            try:
                from voice import TTSManager
                mgr = TTSManager()
                if _TTS_CFG is None:
                    _TTS_CFG = _voice_cfg()
                asyncio.run(mgr.initialize(_TTS_CFG))
                _TTS_MGR = mgr if getattr(mgr, "enabled", False) else None
            except Exception:  # noqa: BLE001
                _TTS_MGR = None
        return _TTS_MGR
def synthesize_audio(
    text: str, character_id: str = "", user_id: int | str | None = None,
) -> tuple[bytes, str] | None:
    mgr = get_tts_manager()
    if mgr is None:
        return None
    kwargs: dict = {}
    try:
        from shisi.voice.character_voice import CharacterVoiceManager
        spec = CharacterVoiceManager().resolve_voice_spec(str(character_id or ""), str(user_id or ""))
        if spec is not None:
            kwargs = spec.synth_kwargs()
    except Exception:  # noqa: BLE001
        kwargs = {}
    from voice.voice_script import to_spoken_script
    script = to_spoken_script(text, max_chars=200)
    if not script:
        return None
    async def _synth():
        return await mgr.synthesize(script, **kwargs)
    try:
        audio = asyncio.run(_synth())
    except Exception:  # noqa: BLE001
        return None
    if not audio or not getattr(audio, "data", None):
        return None
    return audio.data, str(getattr(audio, "fmt", "") or "mp3")
def synthesize_silk(
    text: str, character_id: str = "", user_id: int | str | None = None,
) -> tuple[bytes, str] | None:
    audio = synthesize_audio(text, character_id, user_id)
    if audio is None:
        return None
    data, source_fmt = audio
    try:
        from voice.audio_converter import AudioFormatConverter
        conv = AudioFormatConverter()
        silk = conv.to_silk(data, source_fmt)
        if silk:
            return silk, "silk"
        amr = conv.to_amr(data, source_fmt)
        if amr:
            return amr, "amr"
    except Exception:  # noqa: BLE001
        return None
    return None
def find_wechat_credentials(
    owner_id: int | str, peer: str, *, max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
) -> dict | None:
    try:
        owner_dir = SESSIONS_DIR / str(int(owner_id))
    except Exception:  # noqa: BLE001
        return None
    if not owner_dir.is_dir():
        return None
    best: dict | None = None
    now = time.time()
    for slot_dir in sorted(owner_dir.iterdir()):
        if not slot_dir.is_dir():
            continue
        cred = _read_json(slot_dir / "credentials.json")
        tokens = _read_json(slot_dir / "context_tokens.json")
        meta = tokens.get(str(peer))
        if not cred.get("token") or not isinstance(meta, dict):
            continue
        ts = float(meta.get("ts") or 0)
        age_h = (now - ts) / 3600.0 if ts else 9999.0
        try:
            slot_no = int(str(slot_dir.name).removeprefix("slot"))
        except ValueError:
            slot_no = int(cred.get("slot") or 0)
        item = {
            "token": str(cred.get("token") or ""),
            "base_url": str(cred.get("base_url") or ""),
            "context_token": str(meta.get("token") or ""),
            "age_hours": round(age_h, 1),
            "fresh": age_h < float(max_age_hours),
            "slot": slot_no,
        }
        if item["fresh"]:
            return item
        if best is None or item["age_hours"] < best["age_hours"]:
            best = item
    return best
def _control_plane_for(owner_id: int | str) -> Any:
    try:
        from proactive import runtime_plane
        if not runtime_plane.live_slots(int(owner_id)):
            return None
        return runtime_plane
    except Exception:  # noqa: BLE001
        return None
def send_proactive_voice(
    session_key: str,
    text: str,
    character_id: str = "",
    *,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
) -> tuple[bool, str, int]:
    try:
        from utils import session_key as sk_mod
        sk = str(session_key or "")
        if not sk_mod.is_wechat_key(sk):
            return False, "not_wechat", 0
        parsed = sk_mod.parse(sk)
        owner, peer = parsed.owner, parsed.peer
        if owner is None or not peer:
            return False, "bad_session_key", 0
    except Exception:  # noqa: BLE001
        return False, "bad_session_key", 0
    try:
        from utils.speaker_switches import proactive_voice_via_plane_enabled
        via_plane = proactive_voice_via_plane_enabled()
    except Exception:  # noqa: BLE001
        via_plane = False
    if via_plane:
        plane = _control_plane_for(owner)
        if plane is not None:
            cid = 0
            try:
                ok, reason, cid = plane.enqueue_and_wait(
                    kind=PLANE_KIND,
                    channel="wechat",
                    session_key=sk,
                    owner_id=owner,
                    peer=peer,
                    character_id=str(character_id or ""),
                    message=str(text or ""),
                    timeout=PLANE_RECEIPT_TIMEOUT,
                )
            except Exception as e:  # noqa: BLE001
                return False, f"{type(e).__name__}", 0
            if ok:
                return True, str(reason or "accepted"), int(cid or 0)
            reason_text = str(reason or "send_rejected")[:120]
            if reason_text.startswith("unconfirmed_"):
                cid = int(cid or 0)
                try:
                    cancelled = bool(plane.cancel_send_pending(
                        cid, reason="producer_timeout",
                    )) if cid else False
                except Exception as e:  # noqa: BLE001
                    logger.warning("[proactive_voice] 取消 pending 行失败 cid=%s: %s", cid, e)
                    cancelled = False
                if not cancelled and cid:
                    try:
                        late = plane.wait_for_receipt(cid, timeout=20.0)
                    except Exception:  # noqa: BLE001
                        late = None
                    if str((late or {}).get("status") or "") == "accepted":
                        return True, "accepted_late", cid
                return (
                    (False, "timeout_cancelled", cid) if cancelled
                    else (False, "unconfirmed_claimed", cid)
                )
            return False, reason_text, int(cid or 0)
    creds = find_wechat_credentials(owner, peer, max_age_hours=max_age_hours)
    if creds is None:
        return False, "no_credentials", 0
    try:
        from wechat_direct.wechat_connector import voice_send_blocked
        if voice_send_blocked(
            owner, int(creds.get("slot") or 0), kind="主动语音",
        ):
            return False, "auth_blocked", 0
    except Exception:  # noqa: BLE001 —— 闸模块不可用按未知放行（半更新部署）
        pass
    audio = synthesize_audio(text, character_id, owner)
    if audio is None:
        return False, "tts_unavailable", 0
    data, fmt = audio
    try:
        from wechat_direct.wechat_connector import send_voice_clip_to
        ok, err = send_voice_clip_to(
            peer,
            data,
            fmt,
            context_token=creds.get("context_token") or "",
            token=creds.get("token") or "",
            base_url=creds.get("base_url") or "",
            duration_ms=min(60000, max(1500, len(str(text or "")) * 180)),
            owner_user_id=owner,
            slot=int(creds.get("slot") or 0),
        )
        return bool(ok), ("" if ok else str(err or "send_rejected")[:120]), 0
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}", 0
