import asyncio
import base64
import binascii
import concurrent.futures
import json
import logging
import os
import random
import re
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import requests

from utils.humanize_config import DELAY_MODES
from utils.humanize_config import MAX_SEGMENTS as _SPLIT_MAX_SEGMENTS
from utils.local_time import now_local
from wechat_direct.media_upload import DEFAULT_CDN_BASE_URL

if TYPE_CHECKING:
    from speaker.types import DeliveryResult
logger = logging.getLogger("wechat_direct")
DEFAULT_BASE_URL = "https://ilinkai.weixin.qq.com"
MEDIA_DOWNLOAD_TIMEOUT_S = 15.0
QR_LOGIN_TIMEOUT_S = 480
QR_MAX_REFRESHES = 5
QR_POLL_INTERVAL = 1
AUTH_STATE_IDLE = "idle"
AUTH_STATE_CONNECTING = "connecting"
AUTH_STATE_CONNECTED = "connected"
AUTH_STATE_DEGRADED = "degraded"
AUTH_STATE_NEEDS_REAUTH = "needs_reauth"
AUTH_STATE_DISABLED = "disabled"
AUTH_STATES = frozenset(
    {
        AUTH_STATE_IDLE,
        AUTH_STATE_CONNECTING,
        AUTH_STATE_CONNECTED,
        AUTH_STATE_DEGRADED,
        AUTH_STATE_NEEDS_REAUTH,
        AUTH_STATE_DISABLED,
    }
)
MAX_AUTH_FAILURES = 3
MAX_REAUTH_ROUNDS = 3
REAUTH_BACKOFF_S = (5, 15, 30)
LONG_POLL_TIMEOUT = 35
MAX_CONSECUTIVE_FAILURES = 5
RETRY_DELAY = 5
BACKOFF_DELAY = 60
_RECEIVED_MSGS_MAX = 10000
_CONTEXT_TOKENS_TTL = 86400
_INBOUND_DAILY_LIMIT = 500
_STATE_FILE = Path(__file__).parent.parent / "data" / "wechat_state.json"
_FILE_STATE_LOCK = threading.RLock()
def _atomic_write_json(path: Path | str, payload: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".tmp.{p.name}.{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, p)
def _plane():
    try:
        from proactive import runtime_plane
        return runtime_plane
    except Exception as e:  # noqa: BLE001
        logger.debug("控制面不可用（降级进程内行为）: %s", e)
        return None
@dataclass
class MediaRef:
    encrypt_query_param: str = ""
    full_url: str = ""
    aes_key: bytes | None = None
@dataclass
class ParsedMedia:
    text: str = ""
    voice_text: str = ""
    image_payload: MediaRef | None = None
    voice_media: MediaRef | None = None
    legacy_voice_data: str = ""
    legacy_image_data: str = ""
    unknown_types: list = field(default_factory=list)
def _parse_aes_key(raw) -> bytes | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    if re.fullmatch(r"[0-9a-fA-F]{32}", s):
        return bytes.fromhex(s)
    try:
        decoded = base64.b64decode(s, validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(decoded) == 16:
        return decoded
    if len(decoded) == 32:
        try:
            return bytes.fromhex(decoded.decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            return None
    return None
def _aes_ecb_decrypt(data: bytes, key: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    if len(key) != 16:
        raise ValueError(f"AES key 必须 16 字节，得到 {len(key)}")
    if not data or len(data) % 16 != 0:
        raise ValueError("密文长度必须为 16 的倍数")
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    padded = decryptor.update(data) + decryptor.finalize()
    pad = padded[-1]
    if not 1 <= pad <= 16 or padded[-pad:] != bytes([pad]) * pad:
        raise ValueError("PKCS7 填充非法（key 错误或密文损坏）")
    return padded[:-pad]
def parse_ilink_items(items) -> ParsedMedia:
    parsed = ParsedMedia()
    if not isinstance(items, (list, tuple)):
        return parsed
    for item in items:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type", 0)
        if item_type == 1:
            text_item = item.get("text_item") or {}
            parsed.text = str(text_item.get("text", "") or "")
        elif item_type == 2:
            image_item = item.get("image_item") or {}
            media = image_item.get("media") or {}
            parsed.image_payload = MediaRef(
                encrypt_query_param=str(media.get("encrypt_query_param", "") or ""),
                full_url=str(media.get("full_url", "") or ""),
                aes_key=_parse_aes_key(image_item.get("aeskey")) or _parse_aes_key(media.get("aes_key")),
            )
        elif item_type == 3:
            voice_item = item.get("voice_item")
            if isinstance(voice_item, dict) and voice_item:
                if "voice_data" in voice_item:
                    parsed.legacy_voice_data = str(voice_item.get("voice_data", "") or "")
                else:
                    parsed.voice_text = str(voice_item.get("text", "") or "")
                    media = voice_item.get("media") or {}
                    parsed.voice_media = MediaRef(
                        encrypt_query_param=str(media.get("encrypt_query_param", "") or ""),
                        full_url=str(media.get("full_url", "") or ""),
                        aes_key=_parse_aes_key(media.get("aes_key")),
                    )
            else:
                image_item = item.get("image_item")
                if isinstance(image_item, dict) and image_item.get("image_data"):
                    parsed.legacy_image_data = str(image_item.get("image_data", "") or "")
                else:
                    parsed.unknown_types.append(item_type)
        elif item_type == 34:
            voice_item = item.get("voice_item") or {}
            parsed.legacy_voice_data = str(voice_item.get("voice_data", "") or "")
        else:
            parsed.unknown_types.append(item_type)
    return parsed
def _read_voice_asr_config() -> dict:
    try:
        import yaml
        cfg_path = Path(__file__).parent.parent / "config" / "system.yaml"
        if not cfg_path.exists():
            return {}
        with open(cfg_path, encoding="utf-8") as f:
            full = yaml.safe_load(f) or {}
        ac = ((full.get("voice") or {}).get("asr")) or {}
        for k, v in list(ac.items()):
            if isinstance(v, str) and v.startswith("${") and v.endswith("}"):
                ac[k] = os.environ.get(v[2:-1], "")
        return dict(ac)
    except Exception:  # noqa: BLE001
        return {}
def load_session_state(user_id: int, slot: int = 0) -> dict:
    from wechat_direct import channel_paths
    empty = {
        "connected": False,
        "started_at": 0,
        "bot_id": "",
        "last_activity": 0,
        "messages_today": 0,
        "reconnect_attempts": 0,
        "status": "idle",
        "owner_user_id": int(user_id),
        "slot": int(slot),
    }
    path = channel_paths.state_path(user_id, slot)
    try:
        if path.exists():
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                empty.update(data)
                empty["owner_user_id"] = int(user_id)
                empty["slot"] = int(slot)
    except Exception as e:  # noqa: BLE001
        logger.debug("读取用户通道状态失败 user=%s slot=%s: %s", user_id, slot, e)
    return empty
def save_session_state(user_id: int, slot: int, data: dict) -> None:
    from wechat_direct import channel_paths
    path = channel_paths.state_path(user_id, slot)
    try:
        payload = dict(data)
        payload["owner_user_id"] = int(user_id)
        payload["slot"] = int(slot)
        with _FILE_STATE_LOCK:
            _atomic_write_json(path, payload)
    except Exception as e:  # noqa: BLE001
        logger.debug("保存用户通道状态失败 user=%s slot=%s: %s", user_id, slot, e)
def update_session_state(user_id: int, slot: int, updates: dict) -> dict:
    with _FILE_STATE_LOCK:
        state = load_session_state(user_id, slot)
        state.update(updates)
        save_session_state(user_id, slot, state)
        return state
def save_session_qrcode(user_id: int, slot: int, qrcode_url: str = "", status: str = "waiting") -> None:
    from wechat_direct import channel_paths
    path = channel_paths.qrcode_path(user_id, slot)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "qrcode_url": qrcode_url,
                    "status": status,
                    "timestamp": time.time(),
                    "owner_user_id": int(user_id),
                    "slot": int(slot),
                },
                f,
            )
    except Exception as e:  # noqa: BLE001
        logger.warning("保存用户二维码失败 user=%s: %s", user_id, e)
def load_session_qrcode(user_id: int, slot: int = 0) -> dict:
    from wechat_direct import channel_paths
    path = channel_paths.qrcode_path(user_id, slot)
    if not path.exists():
        return {"qrcode_url": "", "status": "idle", "timestamp": 0}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {"qrcode_url": "", "status": "idle", "timestamp": 0}
    except Exception:  # noqa: BLE001
        return {"qrcode_url": "", "status": "idle", "timestamp": 0}
def _load_state() -> dict:
    try:
        if _STATE_FILE.exists():
            with open(_STATE_FILE, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception as e:  # noqa: BLE001
        logger.debug("读取微信状态文件失败: %s", e)
    return {
        "connected": False,
        "started_at": 0,
        "bot_id": "",
        "last_activity": 0,
        "messages_today": 0,
        "reconnect_attempts": 0,
    }
def _save_state(data: dict) -> None:
    try:
        with _FILE_STATE_LOCK:
            _atomic_write_json(_STATE_FILE, data)
    except Exception as e:  # noqa: BLE001
        logger.debug("保存微信状态文件失败: %s", e)
def _merge_state(updates: dict) -> dict:
    with _FILE_STATE_LOCK:
        state = _load_state()
        state.update(updates)
        _save_state(state)
        return state
_connector: "WeChatConnector | None" = None
def get_connector(user_id: int | None = None, slot: int = 0):
    if user_id is not None:
        from wechat_direct.connector_registry import get_registry
        return get_registry().get(user_id, slot)
    return _connector
def get_wechat_state(user_id: int | None = None, slot: int = 0) -> dict:
    if user_id is not None:
        from wechat_direct.connector_registry import get_registry
        return get_registry().primary_status(user_id)
    conn = _connector
    if conn:
        if conn.token:
            st = conn.get_status()
            st["owner_user_id"] = getattr(conn, "owner_user_id", None)
            return st
        return {**_load_state(), "connected": False}
    return _load_state()
CREDENTIALS_PATH = os.path.expanduser("~/.weixin_cow_credentials.json")
CONTEXT_TOKENS_PATH = str(
    Path(__file__).resolve().parent.parent / "data" / "wechat_context_tokens.json"
)
_TOKEN_DYING_AGE_HOURS = 20.0
def token_window_state(owner_user_id: int | str, slot: int = 0) -> dict:
    result: dict[str, Any] = {
        "state": "error",
        "age_hours": None,
        "ttl_hours": _CONTEXT_TOKENS_TTL / 3600.0,
    }
    try:
        st = load_session_state(int(owner_user_id), int(slot))
        auth = str(st.get("auth_state") or st.get("status") or "")
        if auth == AUTH_STATE_NEEDS_REAUTH:
            result["state"] = "dead"
            result["reason"] = "needs_reauth"
            return result
    except Exception:  # noqa: BLE001 —— 状态读不出来就交给 token 文件判据
        pass
    try:
        from wechat_direct import channel_paths
        path = channel_paths.context_tokens_path(int(owner_user_id), slot)
        if not path.exists():
            result["state"] = "missing"
            return result
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data:
            result["state"] = "empty"
            return result
        best_ts = 0.0
        for entry in data.values():
            if isinstance(entry, dict):
                try:
                    best_ts = max(best_ts, float(entry.get("ts", 0) or 0))
                except (TypeError, ValueError):
                    continue
            else:
                continue
        if best_ts <= 0:
            result["state"] = "empty"
            return result
        age_h = (time.time() - best_ts) / 3600.0
        result["age_hours"] = round(age_h, 2)
        if age_h >= _CONTEXT_TOKENS_TTL / 3600.0:
            result["state"] = "dead"
        elif age_h >= _TOKEN_DYING_AGE_HOURS:
            result["state"] = "dying"
        else:
            result["state"] = "fresh"
        return result
    except Exception:  # noqa: BLE001
        return result
_VOICE_DEAD_SESSION_STATES = frozenset({AUTH_STATE_NEEDS_REAUTH, AUTH_STATE_DISABLED})
_VOICE_DEAD_WINDOW_STATES = frozenset({"dead", "empty", "missing"})
def voice_send_blocked(
    owner_user_id: int | str | None,
    slot: int = 0,
    *,
    kind: str = "语音",
    session_state: str = "",
) -> bool:
    if owner_user_id is None:
        return False
    state = str(session_state or "")
    if state not in _VOICE_DEAD_SESSION_STATES:
        try:
            st = load_session_state(int(owner_user_id), int(slot))
            state = str(st.get("auth_state") or st.get("status") or "")
        except Exception:  # noqa: BLE001 —— 状态读不到按未知放行
            state = ""
    if state in _VOICE_DEAD_SESSION_STATES:
        logger.warning(
            "[wx][step=voice_gate_blocked] kind=%s owner=%s slot=%s reason=session_%s",
            kind, owner_user_id, slot, state,
        )
        return True
    try:
        window = token_window_state(owner_user_id, slot)
    except Exception:  # noqa: BLE001 —— 探针故障按未知放行
        return False
    if window.get("state") in _VOICE_DEAD_WINDOW_STATES:
        logger.warning(
            "[wx][step=voice_gate_blocked] kind=%s owner=%s slot=%s reason=token_window_%s",
            kind, owner_user_id, slot, window.get("state"),
        )
        return True
    return False
_SPLIT_MAX_CHARS = 45
_OUTBOX_TICK = 5.0
def _split_overlong_line(
    line: str,
    max_chars: int,
    *,
    hard_limit: bool = False,
) -> list[str]:
    if len(line) <= max_chars:
        return [line]
    parts: list[str] = []
    buf = ""
    for ch in line:
        buf += ch
        if ch in "。！？!?…":
            parts.append(buf.strip())
            buf = ""
    if buf.strip():
        rest = buf.strip()
        while len(rest) > max_chars:
            parts.append(rest[:max_chars])
            rest = rest[max_chars:]
        if rest:
            parts.append(rest)
    if hard_limit:
        hardened: list[str] = []
        for part in parts:
            if len(part) <= max_chars:
                hardened.append(part)
                continue
            for i in range(0, len(part), max_chars):
                piece = part[i:i + max_chars]
                if piece:
                    hardened.append(piece)
        parts = hardened
    merged: list[str] = []
    for s in parts:
        if merged and len(merged[-1]) + len(s) <= max_chars:
            merged[-1] += s
        else:
            merged.append(s)
    return [s for s in merged if s] or [line]
def _speaker_reply_hard_limit() -> bool:
    try:
        from utils.speaker_switches import speaker_reply_enabled
        return speaker_reply_enabled()
    except Exception:  # noqa: BLE001 —— 开关读取失败不得阻断发送
        return True
def split_reply_for_wechat(
    reply: str,
    max_segments: int = _SPLIT_MAX_SEGMENTS,
    max_chars: int = _SPLIT_MAX_CHARS,
    *,
    hard_limit: bool = False,
) -> list[str]:
    text = (reply or "").strip()
    if not text:
        return []
    if "\n" not in text and len(text) <= max_chars:
        return [text]
    units: list[str] = []
    seps: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line:
            for j, piece in enumerate(
                _split_overlong_line(line, max_chars, hard_limit=hard_limit)
            ):
                seps.append("\n" if (j == 0 and units) else "")
                units.append(piece)
    if not units:
        return [text]
    max_segments = max(1, int(max_segments))
    if len(units) <= max_segments:
        return units
    k = max_segments - 1
    tail = units[k] + "".join(
        sep + unit for sep, unit in zip(seps[k + 1:], units[k + 1:], strict=True)
    )
    segments = [*units[:k], tail]
    return [s for s in segments if s] or [text]
_TIER_PRESET_PER_CHAR_MS = {"fast": 25, "normal": 45, "slow": 90}
_TIER_ALIASES = {"auto": "dynamic"}
_DYNAMIC_TIERS = frozenset({"dynamic", "fast", "normal", "slow"})
_KNOWN_TIERS = _DYNAMIC_TIERS | frozenset(DELAY_MODES)
def _resolve_delay_tier(mode: str | None) -> str:
    m = str(mode or "").strip().lower()
    m = _TIER_ALIASES.get(m, m)
    return m if m in _KNOWN_TIERS else "dynamic"
def _is_bracket_segment(text: str) -> bool:
    s = str(text or "").strip()
    return len(s) >= 2 and s[0] in "[（(" and s[-1] in "]）)"
def is_pure_instruction(text: str) -> bool:
    s = str(text or "")
    if not s.strip():
        return False
    try:
        from utils.prompt_sanitize import _strip_system_markers
    except Exception:  # noqa: BLE001
        return False
    try:
        return _strip_system_markers(s) == ""
    except Exception:  # noqa: BLE001
        return False
def _segment_delay(
    prev: str, *, mode: str | None = None, humanize: Any = None,
) -> float:
    if is_pure_instruction(prev):
        return 0.0
    try:
        if humanize is not None:
            cfg = humanize
        else:
            from utils import humanize_config
            cfg = humanize_config.read_humanize()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[wx][step=humanize_cfg_unreadable] %s", exc)
        return max(0.4, min(1.6, len(prev) * 0.045))
    tier = _resolve_delay_tier(cfg.delay_mode if mode is None else mode)
    if tier == "off":
        return 0.0
    if tier == "fixed":
        base = cfg.fixed_ms / 1000.0
    elif tier == "random":
        base = random.randint(cfg.random_min_ms, cfg.random_max_ms) / 1000.0
    else:
        per_char_ms = _TIER_PRESET_PER_CHAR_MS.get(tier, cfg.per_char_ms)
        base = len(prev) * (per_char_ms / 1000.0)
    if cfg.bracket_delay_ms > 0 and _is_bracket_segment(prev):
        base = cfg.bracket_delay_ms / 1000.0
    return max(cfg.delay_floor_ms / 1000.0, min(cfg.delay_ceil_ms / 1000.0, base))
def _load_credentials(path=None):
    path = path or CREDENTIALS_PATH
    if os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"读取凭证失败: {e}")
    return {}
def _save_credentials(data, path=None):
    path = path or CREDENTIALS_PATH
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w") as f:
            json.dump(data, f)
        logger.info(f"凭证已保存到 {path}")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"保存凭证失败: {e}")
def _save_qr_to_file(qrcode_url="", status="waiting"):
    try:
        project_root = Path(__file__).parent.parent
        qr_file = project_root / "data" / "wechat_qrcode.json"
        qr_file.parent.mkdir(parents=True, exist_ok=True)
        with open(qr_file, "w") as f:
            json.dump({
                "qrcode_url": qrcode_url,
                "status": status,
                "timestamp": time.time(),
            }, f)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"保存二维码到文件失败: {e}")
def _random_wechat_uin():
    import base64
    import random
    val = random.randint(0, 0xFFFFFFFF)
    return base64.b64encode(str(val).encode("utf-8")).decode("utf-8")
_CHANNEL_VERSION = "2.0.0"
_CLIENT_VERSION = "131072"
def _build_headers(token=""):
    headers = {
        "Content-Type": "application/json",
        "AuthorizationType": "ilink_bot_token",
        "X-WECHAT-UIN": _random_wechat_uin(),
        "iLink-App-Id": "bot",
        "iLink-App-ClientVersion": _CLIENT_VERSION,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers
def _ensure_trailing_slash(url: str) -> str:
    return url if url.endswith("/") else url + "/"
def _fetch_qr_code(base_url=DEFAULT_BASE_URL):
    url = _ensure_trailing_slash(base_url) + "ilink/bot/get_bot_qrcode?bot_type=3"
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    return resp.json()
def _poll_qr_status(qrcode, base_url=DEFAULT_BASE_URL, timeout=35):
    from urllib.parse import quote
    url = (_ensure_trailing_slash(base_url) +
           f"ilink/bot/get_qrcode_status?qrcode={quote(qrcode)}")
    headers = {
        "iLink-App-Id": "bot",
        "iLink-App-ClientVersion": _CLIENT_VERSION,
    }
    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.Timeout:
        return {"status": "wait"}
def _api_ok(resp: Any) -> tuple[bool, str]:
    if not isinstance(resp, dict):
        return False, f"响应格式异常: {type(resp).__name__}"
    if resp.get("timeout"):
        return False, "请求超时（送达状态未知，按失败处理）"
    ret = resp.get("ret")
    if ret is None:
        if resp.get("errcode") or resp.get("errmsg"):
            return False, str(resp.get("errmsg") or resp.get("errcode"))
        return True, ""
    try:
        code = int(ret)
    except (TypeError, ValueError):
        return False, f"ret 非数值: {ret!r}"
    if code == 0:
        return True, ""
    return False, f"ret={code} errmsg={resp.get('errmsg', '') or '-'}"
def _post_api(endpoint, body, token="", base_url=DEFAULT_BASE_URL, timeout=15, quiet=False):
    url = _ensure_trailing_slash(base_url) + endpoint
    headers = _build_headers(token)
    body.setdefault("base_info", {}).setdefault("channel_version", _CHANNEL_VERSION)
    try:
        resp = requests.post(url, json=body, headers=headers, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.Timeout:
        if not quiet:
            logger.debug(f"API超时: {endpoint}")
        return {"ret": 0, "msgs": [], "timeout": True}
    except Exception as e:
        if not quiet:
            logger.error(f"API错误 {endpoint}: {e}")
        raise
def _get_updates(get_updates_buf="", token="", base_url=DEFAULT_BASE_URL, timeout=LONG_POLL_TIMEOUT):
    return _post_api("ilink/bot/getupdates", {
        "get_updates_buf": get_updates_buf,
    }, token=token, base_url=base_url, timeout=timeout + 5)
def _send_text(to, text, context_token, token="", base_url=DEFAULT_BASE_URL):
    return _post_api("ilink/bot/sendmessage", {
        "msg": {
            "from_user_id": "",
            "to_user_id": to,
            "client_id": uuid.uuid4().hex[:16],
            "message_type": 2,
            "message_state": 2,
            "item_list": [{"type": 1, "text_item": {"text": text}}],
            "context_token": context_token,
        }
    }, token=token, base_url=base_url)
def _send_typing(to, status, token="", base_url=DEFAULT_BASE_URL):
    return _post_api("ilink/bot/sendtyping", {
        "msg": {"to_user_id": to, "status": int(status)},
    }, token=token, base_url=base_url, timeout=5, quiet=True)
def _send_voice_message(to, audio_data_b64, duration_ms, context_token,
                        token="", base_url=DEFAULT_BASE_URL, fmt="silk"):
    audio_bytes: bytes = b""
    try:
        audio_bytes = base64.b64decode(audio_data_b64)
    except Exception:  # noqa: BLE001 - 非法 base64 交给旧协议原样透传
        audio_bytes = b""
    if audio_bytes:
        uploaded = None
        try:
            from . import media_upload
            uploaded = media_upload.upload_bytes(
                audio_bytes,
                media_type=media_upload.MEDIA_TYPE_VOICE,
                to_user_id=to,
                post_api=_post_api,
                token=token,
                base_url=base_url,
                timeout=20.0,
            )
        except Exception as error:  # noqa: BLE001 - 上传失败才回落，不炸主链
            logger.warning(
                "[wx][step=voice_cdn_failed] target=%s error=%s；回落旧内联协议",
                to, error,
            )
            uploaded = None
        if uploaded is not None:
            msg = media_upload.build_message(
                to_user_id=to,
                item=media_upload.voice_item(
                    uploaded,
                    voice_format=fmt,
                    playtime_ms=duration_ms,
                ),
                context_token=context_token,
                client_id=uuid.uuid4().hex[:16],
            )
            logger.info(
                "[wx][step=voice_cdn_upload] target=%s bytes=%d padded=%d fmt=%s",
                to, uploaded.file_size, uploaded.file_size_ciphertext, fmt,
            )
            return _post_api(
                "ilink/bot/sendmessage", {"msg": msg},
                token=token, base_url=base_url,
            )
    item = {
        "type": 34,
        "voice_item": {
            "voice_data": audio_data_b64,
            "duration": duration_ms,
            "voice_format": fmt,
        },
    }
    return _post_api("ilink/bot/sendmessage", {
        "msg": {
            "from_user_id": "",
            "to_user_id": to,
            "client_id": uuid.uuid4().hex[:16],
            "message_type": 34,
            "message_state": 2,
            "item_list": [item],
            "context_token": context_token,
        }
    }, token=token, base_url=base_url)
NATIVE_VOICE_BUBBLE_ENV = "WECHAT_NATIVE_VOICE_BUBBLE"
def native_voice_bubble_enabled() -> bool:
    return os.getenv(NATIVE_VOICE_BUBBLE_ENV, "0").strip().lower() in {
        "1", "true", "yes", "on",
    }
def _send_audio_file_message(to, audio_data_b64, file_name, context_token,
                             token="", base_url=DEFAULT_BASE_URL, fmt="mp3"):
    audio_bytes = base64.b64decode(audio_data_b64)
    if not audio_bytes:
        raise ValueError("音频内容为空")
    from . import media_upload
    uploaded = media_upload.upload_bytes(
        audio_bytes,
        media_type=media_upload.MEDIA_TYPE_FILE,
        to_user_id=to,
        post_api=_post_api,
        token=token,
        base_url=base_url,
        timeout=20.0,
    )
    msg = media_upload.build_message(
        to_user_id=to,
        item=media_upload.file_item(
            uploaded, file_name or f"voice.{(fmt or 'mp3').lstrip('.')}"
        ),
        context_token=context_token,
        client_id=uuid.uuid4().hex[:16],
    )
    logger.info(
        "[wx][step=voice_file_upload] target=%s bytes=%d fmt=%s",
        to, uploaded.file_size, fmt,
    )
    return _post_api(
        "ilink/bot/sendmessage", {"msg": msg}, token=token, base_url=base_url,
    )
def send_voice_clip_to(to, audio_bytes, fmt="mp3", *, context_token="",
                       token="", base_url=DEFAULT_BASE_URL,
                       duration_ms=3000,
                       owner_user_id: int | str | None = None,
                       slot: int = 0) -> tuple[bool, str]:
    if not audio_bytes:
        return False, "empty_audio"
    if voice_send_blocked(owner_user_id, slot, kind="语音"):
        return False, "auth_blocked"
    try:
        audio_b64 = base64.b64encode(audio_bytes).decode("ascii")
        if native_voice_bubble_enabled():
            from voice.audio_converter import AudioFormatConverter
            converter = AudioFormatConverter()
            silk = converter.to_silk(audio_bytes, fmt)
            silk_fmt = "silk"
            if silk is None:
                silk = converter.to_amr(audio_bytes, fmt)
                silk_fmt = "amr"
            if not silk:
                return False, "transcode_failed"
            resp = _send_voice_message(
                to=to,
                audio_data_b64=base64.b64encode(silk).decode("ascii"),
                duration_ms=duration_ms,
                context_token=context_token,
                token=token, base_url=base_url, fmt=silk_fmt,
            )
        else:
            resp = _send_audio_file_message(
                to=to,
                audio_data_b64=audio_b64,
                file_name=f"voice.{(fmt or 'mp3').lstrip('.')}",
                context_token=context_token,
                token=token, base_url=base_url, fmt=fmt,
            )
        ok, err = _api_ok(resp)
        return bool(ok), ("" if ok else str(err or "send_rejected")[:120])
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}"
def _send_image_message(to, image_data_b64, context_token,
                        token="", base_url=DEFAULT_BASE_URL, image_type="png"):
    item = {
        "type": 3,
        "image_item": {
            "image_data": image_data_b64,
            "image_format": image_type,
        },
    }
    return _post_api("ilink/bot/sendmessage", {
        "msg": {
            "from_user_id": "",
            "to_user_id": to,
            "client_id": uuid.uuid4().hex[:16],
            "message_type": 3,
            "message_state": 2,
            "item_list": [item],
            "context_token": context_token,
        }
    }, token=token, base_url=base_url)
def _send_emoji_message(to, emoji_md5, context_token,
                        token="", base_url=DEFAULT_BASE_URL):
    item = {
        "type": 47,
        "emoji_item": {
            "md5": emoji_md5,
        },
    }
    return _post_api("ilink/bot/sendmessage", {
        "msg": {
            "from_user_id": "",
            "to_user_id": to,
            "client_id": uuid.uuid4().hex[:16],
            "message_type": 47,
            "message_state": 2,
            "item_list": [item],
            "context_token": context_token,
        }
    }, token=token, base_url=base_url)
def _run_async_coro(coro):
    return asyncio.run(coro)
def _call_user_manager(
    mgr, user_id, text, attachments=None, reply_sender=None, message_id: str = "",
    typing_sender=None,
):
    from utils.async_utils import run_on_shared_loop
    async def publish(result: dict) -> str:
        return await asyncio.to_thread(reply_sender, str(result.get("reply") or ""))
    kwargs = {"attachments": attachments}
    if reply_sender is not None:
        kwargs["reply_sender"] = publish
    if typing_sender is not None:
        async def typing_async(on: bool) -> None:
            await asyncio.to_thread(typing_sender, on)
        kwargs["typing_sender"] = typing_async
    if message_id:
        kwargs["message_id"] = str(message_id)
    coro = mgr.process_message(user_id, text, **kwargs)
    try:
        return run_on_shared_loop(coro, timeout=None if reply_sender is not None else 120)
    except concurrent.futures.TimeoutError:
        logger.warning("处理消息超时 (user=%s)", user_id)
        return {"reply": "", "error": "timeout"}
def _log_msg_task_failure(future: "concurrent.futures.Future") -> None:
    if future.cancelled():
        return
    exc = future.exception()
    if exc is not None:
        logger.error("[wx][step=msg_task_failed] 消息处理线程崩溃: %s", exc, exc_info=exc)
class WeChatConnector:
    def __init__(
        self,
        user_manager,
        base_url=DEFAULT_BASE_URL,
        owner_user_id: int | None = None,
        slot: int = 0,
        session_dir: Path | str | None = None,
        credentials_path: str | None = None,
        state_path: str | None = None,
        qrcode_path: str | None = None,
        context_tokens_path: str | None = None,
    ):
        if owner_user_id is None:
            raise ValueError(
                "WeChatConnector 必须绑定 owner_user_id（D16：谁扫码谁聊，"
                "一人一 bot 一条通道）；遗留全局通道形态已废除"
            )
        self.user_manager = user_manager
        self.orchestrator = getattr(user_manager, "_orch", None)
        self.base_url = base_url
        self.owner_user_id = owner_user_id
        self.slot = int(slot)
        self.session_dir = Path(session_dir) if session_dir else None
        self._credentials_path = credentials_path or (
            str(self.session_dir / "credentials.json") if self.session_dir else CREDENTIALS_PATH
        )
        self._owns_credentials_file = bool(credentials_path) or self.session_dir is not None
        self._state_path = state_path or (
            str(self.session_dir / "state.json") if self.session_dir else str(_STATE_FILE)
        )
        self._qrcode_path = qrcode_path or (
            str(self.session_dir / "qrcode.json") if self.session_dir else None
        )
        self._context_tokens_path = context_tokens_path or (
            str(self.session_dir / "context_tokens.json")
            if self.session_dir
            else CONTEXT_TOKENS_PATH
        )
        self.token = ""
        self.bot_id = ""
        self.started_at = 0
        self._stop = False
        self._stop_reason = ""
        self.allow_interactive_login = False
        self.auth_state = AUTH_STATE_IDLE
        self.auth_failures = 0
        self.reauth_attempts = 0
        self.last_error = ""
        self.reauth_required_at = 0.0
        self._terminal_state = False
        self._get_updates_buf = ""
        self._state_lock = threading.RLock()
        self._received_msgs: OrderedDict = OrderedDict()
        self._context_tokens: dict = {}
        self._load_context_tokens()
        self._peer_locks: dict[str, threading.RLock] = {}
        self._last_user_id: str = ""
        self.scanner_wxid: str = ""
        self._msg_executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=2 if owner_user_id is not None else 4,
            thread_name_prefix=f"wx_msg_{owner_user_id or 'legacy'}",
        )
        self._messages_today = 0
        self._last_day = time.strftime("%Y-%m-%d")
        self._last_activity = 0
        self._reconnect_attempts = 0
        self._inbound_daily_limit = _INBOUND_DAILY_LIMIT
        self._inbound_daily_date = ""
        self._inbound_daily_count = 0
    def _session_key(self, peer_wxid: str) -> str:
        if self.owner_user_id is None:
            return peer_wxid
        return f"{int(self.owner_user_id)}:{peer_wxid}"
    @staticmethod
    def _peer_wxid_from_session(session_key: str) -> str:
        m = re.match(r"^\d+:(.+)$", session_key or "")
        return m.group(1) if m else session_key
    def _merge_session_state(self, updates: dict) -> dict:
        if self.owner_user_id is not None:
            return update_session_state(self.owner_user_id, self.slot, updates)
        return _merge_state(updates)
    def _save_local_qr(self, qrcode_url: str = "", status: str = "waiting") -> None:
        if self.owner_user_id is not None:
            save_session_qrcode(self.owner_user_id, self.slot, qrcode_url, status)
        else:
            _save_qr_to_file(qrcode_url, status)
    def _set_auth_state(self, state: str, *, error: str | None = None,
                        persist: bool = True) -> dict:
        if state not in AUTH_STATES:
            raise ValueError(f"非法连接状态: {state!r}")
        self.auth_state = state
        if error is not None:
            self.last_error = str(error)[:500]
        updates = {
            "connected": state == AUTH_STATE_CONNECTED and bool(self.token),
            "status": state,
            "auth_state": state,
            "auth_failures": int(self.auth_failures),
            "reauth_attempts": int(self.reauth_attempts),
            "last_error": self.last_error,
            "reauth_required_at": self.reauth_required_at or None,
        }
        if persist:
            return self._merge_session_state(updates)
        return updates
    def _auth_send_blocked(self, kind: str) -> bool:
        if self._terminal_state or self.auth_state == AUTH_STATE_NEEDS_REAUTH:
            logger.warning(
                "[wx][step=auth_gate_blocked] kind=%s owner=%s state=%s reason=needs_reauth",
                kind, self.owner_user_id, self.auth_state,
            )
            return True
        if self.owner_user_id is None:
            return False
        try:
            window = token_window_state(self.owner_user_id, self.slot)
        except Exception:  # noqa: BLE001 —— 探针故障按未知放行
            return False
        if window.get("state") == "dead":
            logger.warning(
                "[wx][step=auth_gate_blocked] kind=%s owner=%s slot=%s reason=token_window_dead",
                kind, self.owner_user_id, self.slot,
            )
            return True
        return False
    def _delete_invalid_credentials(self) -> bool:
        if not self._owns_credentials_file:
            logger.info(
                "跳过删除非本通道凭证 path=%s owner=%s",
                self._credentials_path, self.owner_user_id,
            )
            return False
        try:
            path = Path(self._credentials_path)
            if path.exists():
                path.unlink()
                logger.info(
                    "已删除无效微信凭证 owner=%s slot=%s", self.owner_user_id, self.slot
                )
                return True
        except OSError as e:  # noqa: BLE001
            logger.warning("删除无效微信凭证失败 path=%s: %s", self._credentials_path, e)
        return False
    def _record_channel_state_event(self, state: str, **extra: Any) -> None:
        if self.owner_user_id is None:
            return
        try:
            from shisi.agent_plane.event_ledger import (
                EVENT_CHANNEL_STATE,
                default_ledger,
            )
            payload = {
                "state": state,
                "owner_user_id": int(self.owner_user_id),
                "slot": int(self.slot),
                "auth_failures": int(self.auth_failures),
                "reauth_attempts": int(self.reauth_attempts),
                "last_error": self.last_error,
                "at": time.time(),
            }
            payload.update(extra)
            default_ledger().append(
                session_key=f"channel:{int(self.owner_user_id)}:{int(self.slot)}",
                event_type=EVENT_CHANNEL_STATE,
                actor="wechat_connector",
                payload=payload,
            )
        except Exception as e:  # noqa: BLE001 —— 账本故障不能阻断通道治理
            logger.debug("写 channel_state 事件失败 owner=%s: %s", self.owner_user_id, e)
    def _auto_reauth(self) -> bool:
        self._set_auth_state(AUTH_STATE_DEGRADED, error=self.last_error or "session_expired")
        for attempt in range(1, MAX_REAUTH_ROUNDS + 1):
            if self._stop:
                return False
            delay = REAUTH_BACKOFF_S[min(attempt - 1, len(REAUTH_BACKOFF_S) - 1)]
            if delay > 0:
                time.sleep(float(delay))
            if self._stop:
                return False
            self.reauth_attempts = attempt
            self._merge_session_state({"reauth_attempts": attempt})
            logger.info(
                "自动重认证第 %d/%d 轮（非交互探测，不生成二维码）owner=%s slot=%s",
                attempt, MAX_REAUTH_ROUNDS, self.owner_user_id, self.slot,
            )
            if self.login(interactive=False):
                self.auth_failures = 0
                self.reauth_attempts = 0
                self._set_auth_state(AUTH_STATE_CONNECTED, error="")
                logger.info("自动重认证成功 owner=%s slot=%s", self.owner_user_id, self.slot)
                return True
        logger.error(
            "自动重认证 %d 轮全部失败 owner=%s slot=%s", MAX_REAUTH_ROUNDS,
            self.owner_user_id, self.slot,
        )
        return False
    def _enter_needs_reauth(self, *, error: str = "") -> None:
        if self._terminal_state:
            return
        self._terminal_state = True
        self.token = ""
        self.bot_id = ""
        self.auth_state = AUTH_STATE_NEEDS_REAUTH
        self.last_error = str(error or "session_expired")[:500]
        self.reauth_required_at = time.time()
        self._delete_invalid_credentials()
        self._merge_session_state(
            {
                "connected": False,
                "status": AUTH_STATE_NEEDS_REAUTH,
                "auth_state": AUTH_STATE_NEEDS_REAUTH,
                "bot_id": "",
                "last_error": self.last_error,
                "reauth_required_at": self.reauth_required_at,
                "reauth_attempts": int(self.reauth_attempts),
                "auth_failures": int(self.auth_failures),
            }
        )
        self._record_channel_state_event(AUTH_STATE_NEEDS_REAUTH)
        if self.owner_user_id is not None:
            try:
                from proactive import runtime_plane
                runtime_plane.presence_release(int(self.owner_user_id), int(self.slot))
            except Exception as e:  # noqa: BLE001
                logger.warning("终态释放 presence 失败 owner=%s: %s", self.owner_user_id, e)
            try:
                from wechat_direct.connector_registry import get_registry
                get_registry().retire(
                    int(self.owner_user_id), int(self.slot), connector=self
                )
            except Exception as e:  # noqa: BLE001
                logger.warning("终态回收 registry 失败 owner=%s: %s", self.owner_user_id, e)
        self._stop = True
        self._stop_reason = AUTH_STATE_NEEDS_REAUTH
        logger.error(
            "[wx][step=needs_reauth] 通道进入终态，需用户重新扫码 owner=%s slot=%s error=%s",
            self.owner_user_id, self.slot, self.last_error,
        )
    def _resolve_send_target(self, to_user: str, kind: str) -> str:
        if self.owner_user_id is not None:
            if not to_user:
                logger.warning(
                    "用户通道主动发送%s被拒绝：必须显式指定 to_user（owner=%s）",
                    kind, self.owner_user_id,
                )
                return ""
            return to_user
        return to_user or self._last_user_id
    def send_text(self, text: str, to_user: str = "") -> bool:
        target = self._resolve_send_target(to_user, "文本")
        if not target:
            return False
        if self._auth_send_blocked("文本"):
            return False
        with self._peer_lock(self._session_key(target)):
            return self._send_text_unlocked(text, target)
    def send_typing(self, to_user: str, on: bool) -> bool:
        target = self._resolve_send_target(to_user, "typing")
        if not target or not self.token:
            return False
        if self._auth_send_blocked("typing"):
            return False
        try:
            resp = _send_typing(
                to=target, status=1 if on else 2,
                token=self.token, base_url=self.base_url,
            )
            ok, _ = _api_ok(resp)
            return ok
        except Exception as e:  # noqa: BLE001
            logger.debug("typing 状态发送失败（忽略）: %s", e)
            return False
    def _send_text_unlocked(self, text: str, to_user: str) -> bool:
        target = self._resolve_send_target(to_user, "文本")
        if not target or not self.token:
            logger.warning("微信主动发送失败: 无目标用户或未登录")
            return False
        if self._auth_send_blocked("文本"):
            return False
        try:
            context_token = self._get_context_token(target)
            resp = _send_text(
                to=target, text=text,
                context_token=context_token,
                token=self.token, base_url=self.base_url,
            )
            ok, errmsg = _api_ok(resp)
            if not ok:
                logger.warning(
                    "微信主动发送失败: %s | target=%s context_token=%s text_len=%d",
                    errmsg, target,
                    "有" if context_token else "空（用户需先给机器人发一条消息）",
                    len(text),
                )
                return False
            logger.info("微信主动发送成功: target=%s text_len=%d", target, len(text))
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("微信主动发送失败: %s", e)
            return False
    def send_voice(self, audio_bytes: bytes, to_user: str = "",
                   duration_ms: int = 0, fmt: str = "silk") -> bool:
        target = self._resolve_send_target(to_user, "语音")
        if not target or not self.token or not audio_bytes:
            logger.warning("发送语音失败: 无目标用户或未登录或无音频数据")
            return False
        if self._auth_send_blocked("语音"):
            return False
        try:
            audio_b64 = base64.b64encode(audio_bytes).decode("utf-8")
            context_token = self._get_context_token(target)
            resp = _send_voice_message(
                to=target, audio_data_b64=audio_b64,
                duration_ms=duration_ms, context_token=context_token,
                token=self.token, base_url=self.base_url, fmt=fmt,
            )
            ok, errmsg = _api_ok(resp)
            if not ok:
                logger.warning(
                    "语音发送失败: %s | target=%s context_token=%s",
                    errmsg, target, "有" if context_token else "空",
                )
                return False
            logger.info("语音发送成功: %d bytes, fmt=%s", len(audio_bytes), fmt)
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("语音发送失败: %s", e)
            return False
    def send_audio_file(self, audio_bytes: bytes, to_user: str = "",
                        fmt: str = "mp3", file_name: str = "") -> bool:
        target = self._resolve_send_target(to_user, "语音")
        if not target or not self.token or not audio_bytes:
            logger.warning("发送语音失败: 无目标用户或未登录或无音频数据")
            return False
        if self._auth_send_blocked("语音文件"):
            return False
        name = file_name or f"voice.{(fmt or 'mp3').lstrip('.')}"
        try:
            context_token = self._get_context_token(target)
            resp = _send_audio_file_message(
                to=target,
                audio_data_b64=base64.b64encode(audio_bytes).decode("utf-8"),
                file_name=name,
                context_token=context_token,
                token=self.token, base_url=self.base_url, fmt=fmt,
            )
            ok, errmsg = _api_ok(resp)
            if not ok:
                logger.warning(
                    "语音发送失败: %s | target=%s context_token=%s",
                    errmsg, target, "有" if context_token else "空",
                )
                return False
            logger.info("语音发送成功: %d bytes, fmt=%s, as=file", len(audio_bytes), fmt)
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("语音发送失败: %s", e)
            return False
    def send_voice_clip(self, audio_bytes: bytes, source_fmt: str = "mp3",
                        to_user: str = "", duration_ms: int = 3000) -> bool:
        if not audio_bytes:
            return False
        if not native_voice_bubble_enabled():
            return self.send_audio_file(audio_bytes, to_user=to_user, fmt=source_fmt)
        from voice.audio_converter import AudioFormatConverter
        converter = AudioFormatConverter()
        silk = converter.to_silk(audio_bytes, source_fmt)
        fmt = "silk"
        if silk is None:
            silk = converter.to_amr(audio_bytes, source_fmt)
            fmt = "amr"
        if not silk:
            logger.warning("语音转码失败，回落文字")
            return False
        return bool(self.send_voice(
            silk, to_user=to_user, duration_ms=duration_ms, fmt=fmt,
        ))
    def send_image(self, image_bytes: bytes, to_user: str = "",
                   image_type: str = "png") -> bool:
        target = self._resolve_send_target(to_user, "图片")
        if not target or not self.token or not image_bytes:
            logger.warning("发送图片失败: 无目标用户或未登录或无图片数据")
            return False
        if self._auth_send_blocked("图片"):
            return False
        try:
            image_b64 = base64.b64encode(image_bytes).decode("utf-8")
            context_token = self._get_context_token(target)
            resp = _send_image_message(
                to=target, image_data_b64=image_b64,
                context_token=context_token,
                token=self.token, base_url=self.base_url,
                image_type=image_type,
            )
            ok, errmsg = _api_ok(resp)
            if not ok:
                logger.warning(
                    "图片发送失败: %s | target=%s context_token=%s",
                    errmsg, target, "有" if context_token else "空",
                )
                return False
            logger.info("图片发送成功: %d bytes", len(image_bytes))
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("图片发送失败: %s", e)
            return False
    def send_emoji(self, emoji_md5: str, to_user: str = "") -> bool:
        target = self._resolve_send_target(to_user, "表情")
        if not target or not self.token or not emoji_md5:
            logger.warning("发表情失败: 无目标用户或未登录或无表情数据")
            return False
        if self._auth_send_blocked("表情"):
            return False
        try:
            context_token = self._get_context_token(target)
            resp = _send_emoji_message(
                to=target, emoji_md5=emoji_md5,
                context_token=context_token,
                token=self.token, base_url=self.base_url,
            )
            ok, errmsg = _api_ok(resp)
            if not ok:
                logger.warning(
                    "表情发送失败: %s | target=%s context_token=%s",
                    errmsg, target, "有" if context_token else "空",
                )
                return False
            logger.info("表情发送成功: md5=%s", emoji_md5)
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("表情发送失败: %s", e)
            return False
    def login(self, interactive: bool = True):
        try:
            _pre = _load_credentials(self._credentials_path)
            self.scanner_wxid = str(_pre.get("user_id") or "")
        except Exception:  # noqa: BLE001
            pass
        if self.token:
            logger.info("尝试用现有 token 快速重连...")
            try:
                test = _get_updates("", self.token, self.base_url, timeout=5)
                if test.get("ret") != -14 and test.get("errcode") != -14:
                    logger.info("现有 token 仍有效，重连成功")
                    self.auth_failures = 0
                    self.reauth_attempts = 0
                    self._set_auth_state(AUTH_STATE_CONNECTED, error="")
                    if interactive:
                        self._save_local_qr("", "connected")
                    return True
            except Exception as e:  # noqa: BLE001
                logger.debug(f"快速重连测试失败: {e}")
            logger.warning("现有 token 已失效，尝试保存的凭证")
            self.token = ""
        qrcode = None
        qrcode_url = ""
        if interactive:
            try:
                qr_resp = _fetch_qr_code(self.base_url)
                qrcode = qr_resp.get("qrcode", "")
                qrcode_url = qr_resp.get("qrcode_img_content", "")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"生成二维码失败（不影响后续）: {e}")
            if qrcode_url:
                self._save_local_qr(qrcode_url, "waiting")
                print(f"\n二维码已就绪: {qrcode_url}\n")
            else:
                self._save_local_qr("", "idle")
        creds = _load_credentials(self._credentials_path)
        if creds.get("token"):
            logger.info("有保存的凭证，尝试快速登录...")
            self.token = creds["token"]
            self.base_url = creds.get("base_url", self.base_url)
            self.bot_id = creds.get("bot_id", "")
            self.scanner_wxid = str(creds.get("user_id") or "")
            try:
                test = _get_updates("", self.token, self.base_url, timeout=3)
                if test.get("ret") != -14 and test.get("errcode") != -14:
                    logger.info("保存的凭证有效，跳过扫码")
                    self.auth_failures = 0
                    self.reauth_attempts = 0
                    self._set_auth_state(AUTH_STATE_CONNECTED, error="")
                    if interactive:
                        self._save_local_qr(qrcode_url or "", "connected")
                    return True
            except Exception as e:  # noqa: BLE001
                logger.debug(f"凭证快速测试失败: {e}")
            logger.warning("保存的凭证已过期")
            self.token = ""
        if not interactive:
            logger.info(
                "非交互登录探测失败：无可用 token/凭证（不生成二维码）owner=%s slot=%s",
                self.owner_user_id, self.slot,
            )
            return False
        if not qrcode:
            logger.error("没有二维码也没有凭证，无法登录")
            return False
        logger.info("等待微信扫码...")
        refresh_count = 0
        deadline = time.time() + QR_LOGIN_TIMEOUT_S
        while time.time() < deadline:
            if self._stop:
                return False
            try:
                status_resp = _poll_qr_status(qrcode, self.base_url)
            except Exception as e:  # noqa: BLE001
                logger.error(f"轮询二维码失败: {e}")
                time.sleep(3)
                continue
            status = status_resp.get("status", "wait")
            if status == "wait":
                pass
            elif status == "scaned":
                print("已扫码，请在手机上确认...")
            elif status == "expired":
                refresh_count += 1
                if refresh_count >= QR_MAX_REFRESHES:
                    print("二维码刷太多次了，重启试试")
                    return False
                print(f"二维码过期，刷新中（{refresh_count}/{QR_MAX_REFRESHES}）...")
                try:
                    qr_resp = _fetch_qr_code(self.base_url)
                    qrcode = qr_resp.get("qrcode", "")
                    qrcode_url = qr_resp.get("qrcode_img_content", "")
                    self._save_local_qr(qrcode_url, "waiting")
                    print(f"新二维码: {qrcode_url}")
                except Exception as e:  # noqa: BLE001
                    logger.error(f"刷新二维码失败: {e}")
                    return False
            elif status == "confirmed":
                bot_token = status_resp.get("bot_token", "")
                bot_id = status_resp.get("ilink_bot_id", "")
                result_base_url = status_resp.get("baseurl", self.base_url)
                if not bot_token or not bot_id:
                    logger.error("登录确认但没拿到 token 或 bot_id")
                    return False
                _save_credentials(
                    {
                        "token": bot_token,
                        "base_url": result_base_url,
                        "bot_id": bot_id,
                        "user_id": status_resp.get("ilink_user_id", ""),
                        "owner_user_id": self.owner_user_id,
                        "slot": self.slot,
                    },
                    self._credentials_path,
                )
                self._save_local_qr(qrcode_url, "connected")
                print(f"微信登录成功！bot_id={bot_id} owner={self.owner_user_id}")
                self.token = bot_token
                self.base_url = result_base_url
                self.bot_id = bot_id
                self.scanner_wxid = str(status_resp.get("ilink_user_id") or "")
                self._reconnect_attempts = 0
                self.auth_failures = 0
                self.reauth_attempts = 0
                from wechat_direct.binding_sync import sync_login_binding
                sync_login_binding(self.owner_user_id, self.scanner_wxid)
                self._set_auth_state(AUTH_STATE_CONNECTED, error="")
                self._merge_session_state({
                    "bot_id": bot_id,
                    "last_activity": time.time(),
                })
                return True
            time.sleep(QR_POLL_INTERVAL)
        print("二维码登录超时")
        self._save_local_qr("", "expired")
        self._set_auth_state(AUTH_STATE_IDLE, error="qr_login_timeout")
        return False
    def run(self):
        global _connector
        if self.owner_user_id is None:
            _connector = self
        interactive = bool(getattr(self, "allow_interactive_login", False))
        self._set_auth_state(AUTH_STATE_CONNECTING)
        if not self.login(interactive=interactive):
            logger.error("微信登录失败 owner=%s slot=%s", self.owner_user_id, self.slot)
            self._reconnect_attempts += 1
            if self._terminal_state:
                return
            if self._stop_reason == AUTH_STATE_DISABLED:
                self._set_auth_state(AUTH_STATE_DISABLED)
                return
            if not interactive:
                self._enter_needs_reauth(error="no_valid_credentials")
                return
            self._set_auth_state(AUTH_STATE_DEGRADED, error=self.last_error or "login_failed")
            self._merge_session_state({"reconnect_attempts": self._reconnect_attempts})
            if self.owner_user_id is not None:
                try:
                    from wechat_direct.connector_registry import get_registry
                    get_registry().retire(
                        int(self.owner_user_id), int(self.slot), connector=self
                    )
                except Exception as e:  # noqa: BLE001
                    logger.warning(
                        "降级回收 registry 失败 owner=%s slot=%s: %s",
                        self.owner_user_id, self.slot, e,
                    )
            return
        self.started_at = time.time()
        self.auth_failures = 0
        self._set_auth_state(AUTH_STATE_CONNECTED, error="")
        self._merge_session_state({
            "started_at": self.started_at,
            "bot_id": self.bot_id,
            "reconnect_attempts": 0,
        })
        logger.info("微信登录成功，开始收消息... owner=%s slot=%s", self.owner_user_id, self.slot)
        if not getattr(self, "_outbox_thread_started", False):
            self._outbox_thread_started = True
            threading.Thread(
                target=self._outbox_thread, name="wx-outbox", daemon=True,
            ).start()
        self._poll_loop()
        if self._terminal_state:
            logger.info(
                "轮询因终态退出，保留 needs_reauth owner=%s slot=%s",
                self.owner_user_id, self.slot,
            )
            return
        self._set_auth_state(
            AUTH_STATE_DISABLED if self._stop_reason == "disabled" else AUTH_STATE_IDLE
        )
    def _poll_loop(self):
        logger.info("进入消息轮询")
        consecutive_failures = 0
        while not self._stop:
            rp = _plane()
            if rp is not None and self.owner_user_id is not None:
                try:
                    if rp.get_desired(self.owner_user_id, self.slot) == "disabled":
                        logger.info(
                            "通道已被全局停用，轮询自停 owner=%s slot=%s",
                            self.owner_user_id, self.slot,
                        )
                        self._stop = True
                        self._stop_reason = "disabled"
                        with suppress(Exception):
                            rp.presence_release(self.owner_user_id, self.slot)
                        with suppress(Exception):
                            from wechat_direct.connector_registry import get_registry
                            get_registry().disconnect(self.owner_user_id, self.slot)
                        break
                    rp.heartbeat(self.owner_user_id, self.slot)
                except Exception as e:  # noqa: BLE001
                    logger.debug("控制面 desired/心跳读写失败（本轮忽略）: %s", e)
            try:
                resp = _get_updates(
                    self._get_updates_buf,
                    token=self.token,
                    base_url=self.base_url,
                )
                ret = resp.get("ret", 0)
                errcode = resp.get("errcode", 0)
                if resp.get("timeout"):
                    consecutive_failures += 1
                    logger.warning(
                        "轮询请求超时（按失败处理，连续 %d/%d 次）owner=%s",
                        consecutive_failures, MAX_CONSECUTIVE_FAILURES, self.owner_user_id,
                    )
                    if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                        time.sleep(BACKOFF_DELAY)
                    else:
                        time.sleep(RETRY_DELAY)
                    continue
                if ret != 0 or errcode != 0:
                    if errcode == -14 or ret == -14:
                        self.auth_failures += 1
                        self._set_auth_state(
                            AUTH_STATE_DEGRADED,
                            error=f"session_expired ret={ret} errcode={errcode}",
                        )
                        self._merge_session_state(
                            {"auth_failures": int(self.auth_failures)}
                        )
                        if self.auth_failures < MAX_AUTH_FAILURES:
                            logger.warning(
                                "会话错误 -14（%d/%d），%d秒后重试...",
                                self.auth_failures, MAX_AUTH_FAILURES,
                                RETRY_DELAY * self.auth_failures,
                            )
                            time.sleep(RETRY_DELAY * self.auth_failures)
                            continue
                        logger.error(
                            "会话过期（累计%d次-14），进入非交互自动重认证...",
                            self.auth_failures,
                        )
                        if self._auto_reauth():
                            self._get_updates_buf = ""
                            consecutive_failures = 0
                            self.auth_failures = 0
                            continue
                        if self._stop_reason == AUTH_STATE_DISABLED:
                            break
                        self._enter_needs_reauth(
                            error=f"session_expired ret={ret} errcode={errcode}"
                        )
                        break
                    consecutive_failures += 1
                    logger.error(f"轮询错误: ret={ret} errcode={errcode}")
                    if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                        time.sleep(BACKOFF_DELAY)
                    else:
                        time.sleep(RETRY_DELAY)
                    continue
                consecutive_failures = 0
                if self.auth_failures or self.auth_state != AUTH_STATE_CONNECTED:
                    self.auth_failures = 0
                    self._set_auth_state(AUTH_STATE_CONNECTED, error="")
                new_buf = resp.get("get_updates_buf", "")
                if new_buf:
                    self._get_updates_buf = new_buf
                msgs = resp.get("msgs", [])
                if msgs:
                    self._last_activity = time.time()
                    self._merge_session_state({"last_activity": self._last_activity})
                for raw_msg in msgs:
                    fut = self._msg_executor.submit(self._handle_message, raw_msg)
                    fut.add_done_callback(_log_msg_task_failure)
            except Exception as e:  # noqa: BLE001
                if self._stop:
                    break
                consecutive_failures += 1
                logger.error(f"轮询异常: {e}")
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    time.sleep(BACKOFF_DELAY)
                else:
                    time.sleep(RETRY_DELAY)
        logger.info("消息轮询结束")
    def _get_context_token(self, user_id: str) -> str:
        entry = self._context_tokens.get(user_id)
        if entry is None:
            return ""
        if isinstance(entry, dict):
            ts = float(entry.get("ts", 0) or 0)
            if ts and (time.time() - ts) > _CONTEXT_TOKENS_TTL:
                return ""
            return entry.get("token", "")  # type: ignore[no-any-return]
        return str(entry)
    def _load_context_tokens(self) -> None:
        path = self._context_tokens_path
        try:
            if not os.path.exists(path):
                return
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return
            now = time.time()
            alive = {
                uid: entry for uid, entry in data.items()
                if isinstance(entry, dict)
                and entry.get("token")
                and (now - float(entry.get("ts", 0) or 0)) <= _CONTEXT_TOKENS_TTL
            }
            self._context_tokens = alive
            logger.info(
                "已恢复 %d 条 context_token（跳过 %d 条过期/无效）",
                len(alive), len(data) - len(alive),
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("context_token 恢复失败（忽略）: %s", e)
    def _save_context_tokens(self) -> None:
        path = self._context_tokens_path
        try:
            with self._state_lock:
                snapshot = dict(self._context_tokens)
            _atomic_write_json(path, snapshot)
        except Exception as e:  # noqa: BLE001
            logger.warning("context_token 保存失败（忽略）: %s", e)
    def _cleanup_context_tokens(self):
        with self._state_lock:
            now = time.time()
            expired = [
                uid for uid, entry in self._context_tokens.items()
                if isinstance(entry, dict) and (now - entry.get("ts", 0)) > _CONTEXT_TOKENS_TTL
            ]
            for uid in expired:
                del self._context_tokens[uid]
            if not expired:
                return
        self._save_context_tokens()
        logger.debug("Cleaned up %d expired context_tokens entries", len(expired))
    def _peer_lock(self, session_key: str):
        with self._state_lock:
            return self._peer_locks.setdefault(session_key, threading.RLock())
    def _drain_outbox(self) -> None:
        rp = _plane()
        if rp is None or self.owner_user_id is None:
            return
        for _ in range(8):
            try:
                row = rp.claim_next_send(
                    channel="wechat",
                    owner_id=self.owner_user_id,
                    slot=self.slot,
                )
            except Exception as e:  # noqa: BLE001
                logger.debug("[wx][step=outbox_claim_failed] %s", e)
                return
            if row is None:
                return
            text = str(row.get("message") or "")
            session_key = str(row.get("session_key") or "")
            peer = str(row.get("peer") or "") or (
                self._peer_wxid_from_session(session_key) if session_key else ""
            )
            cid = int(row["id"])
            claimed_by = str(row.get("claimed_by") or "")
            if not text or not peer:
                try:
                    rp.complete_send(
                        cid, ok=False, reason="no_target", claimed_by=claimed_by,
                    )
                except Exception as e:  # noqa: BLE001
                    logger.debug("[wx][step=outbox_complete_failed] %s", e)
                continue
            if not self.token:
                try:
                    rp.requeue_send(cid, reason="channel_offline")
                except Exception as e:  # noqa: BLE001
                    logger.debug("[wx][step=outbox_requeue_failed] %s", e)
                continue
            kind = str(row.get("kind") or "")
            ok = False
            accepted_body = ""
            try:
                if kind == "proactive_voice":
                    from utils.proactive_voice_delivery import synthesize_audio
                    row_owner = row.get("owner_id")
                    owner = (
                        int(row_owner) if row_owner is not None
                        else self.owner_user_id
                    )
                    character_id = str(row.get("character_id") or "")
                    if voice_send_blocked(
                        self.owner_user_id, self.slot,
                        kind="主动语音", session_state=self.auth_state,
                    ):
                        ok = False
                    else:
                        try:
                            rp.renew_claim(cid, ttl=180.0, claimed_by=claimed_by)
                        except Exception as e:  # noqa: BLE001
                            logger.debug("[wx][step=outbox_renew_failed] %s", e)
                        with self._peer_lock(session_key):
                            audio = synthesize_audio(text, character_id, owner)
                            if audio is None:
                                ok = False
                            else:
                                try:
                                    rp.renew_claim(cid, ttl=180.0, claimed_by=claimed_by)
                                except Exception as e:  # noqa: BLE001
                                    logger.debug("[wx][step=outbox_renew_failed] %s", e)
                                audio_bytes, fmt = audio
                                ok, _err = send_voice_clip_to(
                                    peer,
                                    audio_bytes,
                                    fmt,
                                    context_token=self._get_context_token(peer) or "",
                                    token=self.token,
                                    base_url=self.base_url,
                                    duration_ms=min(
                                        60000, max(1500, len(text) * 180)
                                    ),
                                    owner_user_id=self.owner_user_id,
                                    slot=self.slot,
                                )
                    accepted_body = text if ok else ""
                elif kind in ("proactive", "important_date", "manual", "reminder"):
                    from utils.humanize_delivery import direct_send_proactive_result
                    accepted_any, complete, accepted_body = direct_send_proactive_result(
                        self, peer, text,
                    )
                    ok = accepted_any if kind == "reminder" else complete
                    if accepted_any and not complete:
                        logger.warning(
                            "[wx][step=partial_delivery] kind=%s peer=%s 已受理前缀但未完整",
                            kind, peer,
                        )
                else:
                    ok = self.send_text(text, to_user=peer)
                    accepted_body = text if ok else ""
            except Exception as e:  # noqa: BLE001
                logger.warning("[wx][step=outbox_send_error] %s", e)
            try:
                rp.complete_send(
                    cid, ok=ok, reason="" if ok else "send_api_rejected",
                    slot=self.slot, accepted_text=accepted_body,
                    claimed_by=claimed_by,
                )
            except Exception as e:  # noqa: BLE001
                logger.debug("[wx][step=outbox_complete_failed] %s", e)
    def _outbox_thread(self) -> None:
        while not self._stop:
            time.sleep(_OUTBOX_TICK)
            self._drain_outbox()
    def _character_id_for(self, peer: str) -> str:
        try:
            from utils.character_resolver import resolve_character_id
            return str(
                resolve_character_id(self._session_key(peer), self.user_manager) or ""
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[wx][step=character_resolve_failed] %s", exc)
            return "default"
    def humanize_scope(self, peer: str) -> tuple[str, str]:
        return (self._session_key(peer), self._character_id_for(peer))
    def _humanize_for(self, peer: str):
        from utils.humanize_config import read_humanize
        user_key, character_id = self.humanize_scope(peer)
        return read_humanize(user_key, character_id)
    def _split_cap_for(self, peer: str, humanize: Any = None) -> int:
        try:
            cfg = humanize if humanize is not None else self._humanize_for(peer)
            return int(cfg.max_segments)
        except Exception:  # noqa: BLE001
            return _SPLIT_MAX_SEGMENTS
    def send_reply_segments_result(
        self, peer: str, reply: str, *, context_token: str = ""
    ) -> "DeliveryResult":
        from speaker import DeliveryResult, Speaker, UtteranceIntent
        if self._auth_send_blocked("回复"):
            reason = (
                "auth_needs_reauth"
                if (self._terminal_state or self.auth_state == AUTH_STATE_NEEDS_REAUTH)
                else "auth_token_window_dead"
            )
            return DeliveryResult(accepted=False, channel="reply", reason=reason)
        session_key, character_id = self.humanize_scope(peer)
        humanize = None
        try:
            humanize = self._humanize_for(peer)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[wx][step=humanize_scope_unreadable] %s", exc)
        segments = Speaker().express(
            UtteranceIntent("reply", session_key, character_id),
            reply,
            max_segments=self._split_cap_for(peer, humanize),
        )
        if not segments:
            return DeliveryResult(accepted=False, channel="reply", reason="empty_text")
        accepted: list[str] = []
        for idx, segment in enumerate(segments):
            try:
                if idx:
                    time.sleep(_segment_delay(segments[idx - 1], humanize=humanize))
                response = _send_text(
                    to=peer, text=segment,
                    context_token=self._get_context_token(peer) or context_token,
                    token=self.token, base_url=self.base_url,
                )
                ok, error = _api_ok(response)
                if not ok:
                    logger.warning("[wx][step=reply_send_failed] peer=%s part=%s error=%s", peer, idx + 1, error)
                    return DeliveryResult(
                        accepted=False,
                        accepted_text="\n".join(accepted),
                        segments=tuple(accepted),
                        channel="reply",
                        reason=str(error),
                    )
                accepted.append(segment)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[wx][step=reply_send_failed] peer=%s part=%s error=%s", peer, idx + 1, exc)
                return DeliveryResult(
                    accepted=False,
                    accepted_text="\n".join(accepted),
                    segments=tuple(accepted),
                    channel="reply",
                    reason=str(exc),
                )
        return DeliveryResult(
            accepted=True,
            accepted_text="\n".join(accepted),
            segments=tuple(accepted),
            channel="reply",
        )
    def send_reply_segments(self, peer: str, reply: str, *, context_token: str = "") -> str:
        return self.send_reply_segments_result(
            peer, reply, context_token=context_token
        ).accepted_text
    def _inbound_quota_allow(self) -> bool:
        today = now_local().date().isoformat()
        with self._state_lock:
            if self._inbound_daily_date != today:
                self._inbound_daily_date = today
                self._inbound_daily_count = 0
            if self._inbound_daily_count >= self._inbound_daily_limit:
                return False
            self._inbound_daily_count += 1
            return True
    def _handle_message(self, raw_msg):
        msg_type = raw_msg.get("message_type", 0)
        if msg_type not in (1, 3, 34):
            logger.info(
                "[wx][step=msg_type_skipped] msg_type=%s from=%s",
                msg_type, raw_msg.get("from_user_id", ""),
            )
            return
        if self.owner_user_id is not None and not self._inbound_quota_allow():
            logger.warning(
                "[wx][step=inbound_quota_exceeded] owner=%s msg_type=%s peer=%s",
                self.owner_user_id, msg_type, raw_msg.get("from_user_id", ""),
            )
            return
        msg_id = str(raw_msg.get("message_id", raw_msg.get("seq", "")))
        from_user = raw_msg.get("from_user_id", "")
        context_token = raw_msg.get("context_token", "")
        rp = _plane()
        use_plane = rp is not None and bool(msg_id) and self.owner_user_id is not None
        plane_claimed = False
        if use_plane:
            try:
                plane_claimed = bool(
                    rp.inbound_claim(
                        msg_id,
                        self._session_key(from_user) if from_user else "",
                    )
                )
            except Exception as e:  # noqa: BLE001
                logger.debug("[wx][step=inbound_claim_failed] msg_id=%s error=%s", msg_id, e)
                plane_claimed = True
            if not plane_claimed:
                logger.info(
                    "[wx][step=inbound_replay_skipped] msg_id=%s owner=%s",
                    msg_id, self.owner_user_id,
                )
                return
        else:
            with self._state_lock:
                if msg_id in self._received_msgs:
                    return
                self._received_msgs[msg_id] = True
                while len(self._received_msgs) > _RECEIVED_MSGS_MAX:
                    self._received_msgs.popitem(last=False)
        self._cleanup_context_tokens()
        if context_token and from_user:
            with self._state_lock:
                self._context_tokens[from_user] = {"token": context_token, "ts": time.time()}
            self._save_context_tokens()
        if not from_user:
            return
        with self._state_lock:
            self._last_user_id = from_user
        try:
            with self._peer_lock(self._session_key(from_user)):
                self._handle_message_serial(raw_msg, msg_id, from_user, context_token)
        except Exception:
            if use_plane and plane_claimed:
                with suppress(Exception):
                    rp.inbound_release(msg_id)
            raise
        if use_plane and plane_claimed:
            try:
                rp.inbound_done(msg_id)
            except Exception as e:  # noqa: BLE001
                logger.debug("[wx][step=inbound_done_failed] msg_id=%s error=%s", msg_id, e)
    def _handle_message_serial(self, raw_msg, msg_id, from_user, context_token):
        if self.owner_user_id is not None:
            if self.scanner_wxid:
                if str(from_user) != self.scanner_wxid:
                    logger.warning(
                        "[wx][step=non_scanner_rejected] msg_id=%s from=%s owner=%s",
                        msg_id, from_user, self.owner_user_id,
                    )
                    return
            else:
                logger.error(
                    "[wx][step=scanner_id_missing] owner=%s 凭证缺扫码人 id，"
                    "fail-open 放行（登录链需修复）", self.owner_user_id,
                )
        parsed = parse_ilink_items(raw_msg.get("item_list", []))
        text = parsed.text
        voice_data = parsed.legacy_voice_data
        image_data = parsed.legacy_image_data
        if parsed.unknown_types:
            logger.info(
                "[wx][step=media_unknown_type] msg_id=%s user=%s item_types=%s",
                msg_id, from_user, parsed.unknown_types,
            )
        if not text and parsed.voice_text:
            text = parsed.voice_text
            logger.info("[wx][step=voice_text] msg_id=%s user=%s text_len=%d",
                        msg_id, from_user, len(text))
            self._record_media_step(from_user, "voice_text", msg_id=msg_id,
                                    text_len=len(text))
        elif not text and parsed.voice_media is not None:
            text = self._voice_media_to_text(parsed.voice_media, msg_id, from_user)
            if not text:
                self._send_media_unsupported_notice(from_user, context_token,
                                                    kind="voice_unsupported")
                return
        if parsed.image_payload is not None:
            mode, _vision_model, _max_bytes = self._image_mode()
            if mode == "off":
                logger.info("[wx][step=image_unsupported] msg_id=%s user=%s reason=mode_off",
                            msg_id, from_user)
                self._record_media_step(from_user, "image_unsupported",
                                        msg_id=msg_id, reason="mode_off")
            else:
                raw = self._download_media(parsed.image_payload, msg_id=msg_id,
                                           user=from_user, kind="image")
                if raw:
                    if len(raw) > _max_bytes:
                        logger.info("[wx][step=image_unsupported] msg_id=%s user=%s "
                                    "reason=oversized bytes=%d",
                                    msg_id, from_user, len(raw))
                        self._record_media_step(from_user, "image_unsupported",
                                                msg_id=msg_id, reason="oversized",
                                                bytes=len(raw))
                    else:
                        image_data = base64.b64encode(raw).decode("ascii")
                else:
                    logger.info("[wx][step=image_download_failed] msg_id=%s user=%s",
                                msg_id, from_user)
                    self._record_media_step(from_user, "image_download_failed",
                                            msg_id=msg_id)
            if not image_data and not text:
                logger.info("[wx][step=image_unsupported] msg_id=%s user=%s reason=no_usable_image",
                            msg_id, from_user)
                self._record_media_step(from_user, "image_unsupported",
                                        msg_id=msg_id, reason="no_usable_image")
                self._send_media_unsupported_notice(from_user, context_token)
                return
        if not text and not voice_data and not image_data:
            logger.debug("消息无文本/语音/图片内容 msg_id=%s user=%s", msg_id, from_user)
            return
        attachments: list = []
        if image_data:
            mode, vision_model, max_bytes = self._image_mode()
            if mode != "off":
                from multimodal.image_attachment import build_attachments
                parts = build_attachments([image_data])
                raw_len = len(base64.b64decode(image_data)) if parts else 0
                oversized = not parts or raw_len > max_bytes
                if not oversized and (mode == "direct" or vision_model):
                    attachments = parts
                    logger.info(
                        "[wx][step=image_direct] msg_id=%s user=%s parts=%d",
                        msg_id, from_user, len(parts),
                    )
                    self._record_media_step(from_user, "image_direct",
                                            msg_id=msg_id, parts=len(parts),
                                            bytes=raw_len)
                elif mode in ("auto", "describe"):
                    desc = self._describe_image(image_data)
                    if desc:
                        text = (
                            f"{text}\n[你亲眼看到：{desc}]" if text else f"[你亲眼看到：{desc}]"
                        )
                        logger.info(
                            "[wx][step=image_describe] msg_id=%s user=%s len=%d",
                            msg_id, from_user, len(desc),
                        )
        if not text and voice_data:
            asr_text = self._transcribe_voice(voice_data)
            if asr_text:
                text = asr_text
                logger.info("[wx][step=asr] msg_id=%s user=%s text_len=%d",
                            msg_id, from_user, len(text))
            else:
                logger.info("[wx][step=asr_unavailable] msg_id=%s user=%s", msg_id, from_user)
        if image_data and not attachments and not text:
            logger.info("[wx][step=image_unsupported] msg_id=%s user=%s reason=no_usable_image",
                        msg_id, from_user)
            self._record_media_step(from_user, "image_unsupported",
                                    msg_id=msg_id, reason="no_usable_image")
            self._send_media_unsupported_notice(from_user, context_token)
            return
        if attachments and not text:
            text = "[图片]"
            logger.info("[wx][step=image_placeholder] msg_id=%s user=%s", msg_id, from_user)
        from utils.local_time import now_local
        today = now_local().strftime("%Y-%m-%d")
        with self._state_lock:
            if today != self._last_day:
                self._messages_today = 0
                self._last_day = today
            self._messages_today += 1
            _today_count = self._messages_today
        self._merge_session_state({"messages_today": _today_count})
        t_start = time.perf_counter()
        session_key = self._session_key(from_user)
        logger.info(
            "[wx][step=receive] msg_id=%s owner=%s peer=%s session=%s text_len=%d",
            msg_id, self.owner_user_id, from_user, session_key, len(text),
        )
        _agent_thread_id = ""
        try:
            import hashlib as _hashlib

            from agent_core import events as _ac_events
            from agent_core import threads as _ac_threads
            _media_kinds: list[str] = []
            if image_data or parsed.image_payload is not None:
                _media_kinds.append("image")
            if voice_data or parsed.voice_media is not None or parsed.voice_text:
                _media_kinds.append("voice")
            _agent_thread_id = _ac_threads.open_thread(
                user_key=session_key, session_key=session_key, character_id="",
            ) or ""
            _ac_events.record_event(
                "user_msg",
                session_key=session_key,
                turn_id=_ac_events.turn_key(msg_id),
                thread_id=_agent_thread_id,
                role="user",
                source="wechat",
                payload={
                    "msg_id": msg_id,
                    "text_len": len(text or ""),
                    "text_sha256": _hashlib.sha256(
                        (text or "").encode("utf-8")
                    ).hexdigest()[:16],
                    "has_media": bool(_media_kinds),
                    "media_kinds": _media_kinds,
                    "attachments_count": len(attachments),
                },
                dedupe_key=f"user_msg:{msg_id}" if msg_id else "",
            )
        except Exception as _agent_exc:  # noqa: BLE001 —— 影子写绝不改真实行为
            logger.debug("[agent_core][step=hook_inbound_skipped] %s", _agent_exc)
        try:
            from agent_core import commitment_gate as _ac_gate_mod
            from agent_core import commitments as _ac_commitments
            from agent_core import events as _ac_events
            from utils.speaker_switches import speaker_proactive_enabled as _ac_speaker_on
            _receipt_text = str(text or "").strip()
            if (
                _receipt_text
                and _ac_events.enabled()
                and _ac_speaker_on()
            ):
                for _c in _ac_commitments.list_open_commitments(str(session_key)) or []:
                    _detail = str(_c.get("detail") or "")
                    _cid = str(_c.get("commitment_id") or "")
                    if (
                        _detail and _cid
                        and _ac_gate_mod.should_close(_detail, _receipt_text)
                        and _ac_commitments.close_commitment(
                            _cid, reason="user_receipt", user_key=str(session_key),
                        )
                    ):
                        logger.info(
                            "[agent_core][step=commitment_closed_inbound] cid=%s", _cid,
                        )
        except Exception as _agent_exc:  # noqa: BLE001 —— 影子读绝不改真实行为
            logger.debug("[agent_core][step=hook_inbound_close_skipped] %s", _agent_exc)
        sent_reply: dict[str, Any] = {}
        def publish(reply: str) -> str:
            if sent_reply:
                return str(sent_reply["accepted"])
            result = self.send_reply_segments_result(
                from_user, reply, context_token=context_token
            )
            accepted = result.accepted_text
            _segment_cap = self._split_cap_for(from_user)
            sent_reply.update(accepted=accepted, complete=bool(result.accepted))
            try:
                from agent_core import events as _ac_events
                _ac_turn = _ac_events.turn_key(msg_id)
                _ac_events.record_event(
                    "agent_msg",
                    session_key=session_key,
                    turn_id=_ac_turn,
                    thread_id=_agent_thread_id,
                    source="wechat",
                    payload={
                        "phase": "sent",
                        "msg_id": msg_id,
                        "accepted_len": len(result.accepted_text),
                        "complete": bool(result.accepted),
                        "segment_cap": _segment_cap,
                        "turn_id": _ac_turn,
                    },
                    dedupe_key=f"agent_msg:sent:{msg_id}" if msg_id else "",
                )
            except Exception as _agent_exc:  # noqa: BLE001
                logger.debug("[agent_core][step=hook_sent_skipped] %s", _agent_exc)
            return accepted
        def typing_hook(on: bool) -> None:
            self.send_typing(from_user, on)
        try:
            result = _call_user_manager(
                self.user_manager, session_key, text, attachments, reply_sender=publish,
                message_id=msg_id, typing_sender=typing_hook,
            )
            t_elapsed = time.perf_counter() - t_start
        except Exception as e:  # noqa: BLE001
            logger.exception(
                "[wx][step=route_error] msg_id=%s session=%s error=%s",
                msg_id, session_key, e,
            )
            try:
                from utils.fallback_lines import get_fallback_line
                from utils.reply_mode import read_reply_mode
                _uk, _mode_cid = self.humanize_scope(from_user)
                _exc_text = get_fallback_line(
                    None, "exception", read_reply_mode(_uk, _mode_cid)
                )
            except Exception:  # noqa: BLE001
                _exc_text = "刚才好像出问题了，再说一次好吗"
            _exc_repr = f"{type(e).__name__}: {e}"
            if any(kw in _exc_repr for kw in ("API Key", "api_key", "供应商", "provider")):
                _exc_text += "（请到网页控制台 → 系统设置 → LLM 配置，检查你的 API Key）"
            try:
                _send_text(
                    to=from_user, text=_exc_text,
                    context_token=self._get_context_token(from_user) or context_token,
                    token=self.token, base_url=self.base_url,
                )
            except Exception:  # noqa: BLE001
                logger.exception("[wx][step=notify_fail] msg_id=%s session=%s", msg_id, session_key)
            return
        if not isinstance(result, dict):
            logger.warning(
                "[wx][step=route_bad_result] msg_id=%s session=%s result_type=%s",
                msg_id, session_key, type(result),
            )
            result = {}
        reply = result.get("reply", "")
        error = result.get("error", "")
        process_time = result.get("process_time")
        if not reply:
            logger.warning(
                "[wx][step=empty_reply] msg_id=%s session=%s error=%s elapsed=%.2fs",
                msg_id, session_key, error or "unknown", t_elapsed,
            )
            try:
                from utils.fallback_lines import get_fallback_line
                from utils.reply_mode import read_reply_mode
                _cid = result.get("character_id") or result.get("character") or None
                _uk, _mode_cid = self.humanize_scope(from_user)
                reply = get_fallback_line(
                    _cid, "empty_reply", read_reply_mode(_uk, _mode_cid)
                )
            except Exception:  # noqa: BLE001
                reply = "刚才没接上，你再说一句？"
        else:
            logger.info(
                "[wx][step=llm_done] msg_id=%s session=%s reply_len=%d elapsed=%.2fs llm_time=%s",
                msg_id, session_key, len(reply), t_elapsed, process_time,
            )
        voice_result = result.get("voice")
        voice_only = bool(result.get("voice_only")) and bool(voice_result)
        if not sent_reply and not voice_only:
            publish(reply)
        if not voice_only:
            if not sent_reply.get("complete"):
                return
            logger.info("[wx][step=reply_accepted] msg_id=%s session=%s", msg_id, session_key)
        voice_sent = False
        voice_fmt = ""
        duration_ms = 0
        if voice_result:
            try:
                from voice.audio_result import coerce_voice_payload
                voice_data, voice_fmt = coerce_voice_payload(voice_result)
                duration_ms = result.get("voice_duration_ms", 3000)
                voice_sent = bool(self.send_voice_clip(
                    voice_data, voice_fmt,
                    to_user=from_user, duration_ms=duration_ms,
                ))
            except Exception as e:  # noqa: BLE001
                logger.warning("[wx][step=voice_failed] msg_id=%s user=%s error=%s",
                               msg_id, from_user, e)
        if voice_only:
            if voice_sent:
                logger.info("[wx][step=voice_sent] msg_id=%s session=%s",
                            msg_id, session_key)
                try:
                    from agent_core import events as _ac_events
                    _ac_turn = _ac_events.turn_key(msg_id)
                    _ac_events.record_event(
                        "agent_msg",
                        session_key=session_key,
                        turn_id=_ac_turn,
                        thread_id=_agent_thread_id,
                        source="wechat",
                        payload={
                            "phase": "voice_sent",
                            "msg_id": msg_id,
                            "voice_fmt": str(voice_fmt),
                            "duration_ms": int(duration_ms or 0),
                            "reply_len": len(reply or ""),
                            "turn_id": _ac_turn,
                        },
                        dedupe_key=f"agent_msg:voice:{msg_id}" if msg_id else "",
                    )
                except Exception as _agent_exc:  # noqa: BLE001
                    logger.debug("[agent_core][step=hook_voice_skipped] %s", _agent_exc)
            else:
                logger.info("[wx][step=voice_only_fallback_text] msg_id=%s session=%s",
                            msg_id, session_key)
                publish(reply)
    def _download_media(self, ref: MediaRef, timeout: float = MEDIA_DOWNLOAD_TIMEOUT_S,
                        msg_id: str = "", user: str = "", kind: str = "media") -> bytes | None:
        if ref is None or (not ref.full_url and not ref.encrypt_query_param):
            logger.info("[wx][step=media_download_failed] msg_id=%s user=%s kind=%s reason=empty_ref",
                        msg_id, user, kind)
            return None
        url = ref.full_url or (
            f"{DEFAULT_CDN_BASE_URL}/download?encrypted_query_param={quote(ref.encrypt_query_param, safe='')}"
        )
        try:
            resp = requests.get(url, timeout=timeout)
            resp.raise_for_status()
            data = resp.content
            if ref.aes_key:
                data = _aes_ecb_decrypt(data, ref.aes_key)
            logger.info(
                "[wx][step=media_downloaded] msg_id=%s user=%s kind=%s bytes=%d encrypted=%s",
                msg_id, user, kind, len(data), ref.aes_key is not None,
            )
            return data or None
        except Exception as e:  # noqa: BLE001
            logger.info("[wx][step=media_download_failed] msg_id=%s user=%s kind=%s error=%s",
                        msg_id, user, kind, e)
            return None
    def _voice_asr_available(self) -> bool:
        cfg = _read_voice_asr_config()
        return bool(cfg.get("enabled", False)) and bool(cfg.get("api_base"))
    def _voice_media_to_text(self, ref: MediaRef, msg_id: str, from_user: str) -> str:
        if not self._voice_asr_available():
            logger.info("[wx][step=voice_unavailable] msg_id=%s user=%s reason=asr_disabled",
                        msg_id, from_user)
            self._record_media_step(from_user, "voice_unavailable",
                                    msg_id=msg_id, reason="asr_disabled")
            return ""
        silk = self._download_media(ref, msg_id=msg_id, user=from_user, kind="voice")
        if not silk:
            logger.info("[wx][step=voice_unavailable] msg_id=%s user=%s reason=download_failed",
                        msg_id, from_user)
            self._record_media_step(from_user, "voice_unavailable",
                                    msg_id=msg_id, reason="download_failed")
            return ""
        asr_text = self._transcribe_voice(base64.b64encode(silk).decode("ascii"))
        if not asr_text:
            logger.info("[wx][step=voice_unavailable] msg_id=%s user=%s reason=asr_empty",
                        msg_id, from_user)
            self._record_media_step(from_user, "voice_unavailable",
                                    msg_id=msg_id, reason="asr_empty")
        return asr_text
    def _send_media_unsupported_notice(
        self, peer: str, context_token: str = "", kind: str = "image_unsupported",
    ) -> None:
        try:
            from utils.fallback_lines import get_fallback_line
            from utils.reply_mode import read_reply_mode
            _uk, _mode_cid = self.humanize_scope(peer)
            line = get_fallback_line(None, kind, read_reply_mode(_uk, _mode_cid))
        except Exception:  # noqa: BLE001
            logger.debug("[wx][step=fallback_line_failed] 降级话术获取失败，跳过媒体占位回复")
            return
        try:
            self.send_reply_segments(peer, line, context_token=context_token)
        except Exception as e:  # noqa: BLE001
            logger.warning("[wx][step=reply_send_failed] peer=%s error=%s", peer, e)
    def _record_media_step(self, from_user: str, step: str, **meta: Any) -> None:
        try:
            from shisi.agent_plane.event_ledger import default_ledger
            default_ledger().append(
                session_key=self._session_key(from_user),
                event_type="media_step",
                actor="wechat_connector",
                payload={"step": step, **meta},
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("[wx][step=media_step_ledger_failed] error=%s", e)
    def _image_mode(self) -> tuple:
        cfg = getattr(self, "_image_cfg", None)
        if cfg is None:
            cfg = {"mode": "auto", "vision_model": "", "max_bytes": 5242880}
            try:
                import yaml
                cfg_path = Path(__file__).parent.parent / "config" / "system.yaml"
                if cfg_path.exists():
                    with open(cfg_path, encoding="utf-8") as f:
                        full = yaml.safe_load(f) or {}
                    img = ((full.get("multimodal") or {}).get("image")) or {}
                    cfg = {
                        "mode": img.get("mode", cfg["mode"]),
                        "vision_model": img.get("vision_model", cfg["vision_model"]),
                        "max_bytes": img.get("max_bytes", cfg["max_bytes"]),
                    }
            except Exception:
                pass
            self._image_cfg = cfg
        return str(cfg.get("mode", "auto")), (cfg.get("vision_model") or ""), int(cfg.get("max_bytes", 5242880))
    def _describe_image(self, image_data: str) -> str:
        try:
            from multimodal.multimodal_processor import VisionHandler
            if getattr(self, "_vision_handler", None) is None:
                llm = None
                if self.orchestrator:
                    llm = getattr(self.orchestrator, "components", {}).get("llm")
                self._vision_handler = VisionHandler(llm)
            result = _run_async_coro(self._vision_handler.process(image_data))
            desc = (result or {}).get("text", "") or ""
            if desc.startswith("[收到一张图片"):
                return ""
            return desc
        except Exception as e:
            logger.warning("图片描述失败: %s", e)
            return ""
    def _transcribe_voice(self, voice_data_b64: str) -> str:
        try:
            from multimodal.multimodal_processor import ASRHandler
            if getattr(self, "_asr_handler", None) is None:
                self._asr_handler = ASRHandler(_read_voice_asr_config())
            handler: ASRHandler = self._asr_handler
            result = _run_async_coro(handler.process(voice_data_b64, source_format="silk"))
            text = (result or {}).get("text", "")
            if text.startswith("[语音消息"):
                return ""
            return text
        except Exception as e:
            logger.warning("ASR 转录失败: %s", e)
            return ""
    def get_status(self):
        from utils.local_time import now_local
        today = now_local().strftime("%Y-%m-%d")
        if today != self._last_day:
            self._messages_today = 0
            self._last_day = today
        return {
            "connected": bool(self.token)
            and self.auth_state
            not in (AUTH_STATE_DEGRADED, AUTH_STATE_NEEDS_REAUTH, AUTH_STATE_DISABLED),
            "auth_state": self.auth_state,
            "auth_failures": int(self.auth_failures),
            "reauth_attempts": int(self.reauth_attempts),
            "reauth_required_at": self.reauth_required_at or None,
            "last_error": self.last_error,
            "uptime_seconds": time.time() - self.started_at if self.started_at else 0,
            "bot_id": self.bot_id,
            "last_activity": self._last_activity or None,
            "messages_today": self._messages_today,
            "reconnect_attempts": self._reconnect_attempts,
        }
    def stop(self):
        self._stop = True
        self._stop_reason = self._stop_reason or AUTH_STATE_DISABLED
        with suppress(Exception):
            self._msg_executor.shutdown(wait=False)
        if not self._terminal_state:
            self._set_auth_state(AUTH_STATE_DISABLED)
        logger.info("微信连接器已停止 owner=%s slot=%s", self.owner_user_id, self.slot)
