from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("humanize_delivery")
_READ_WARNED = False
def humanize_proactive_split_enabled(
    user_key: str | None = None, character_id: str | None = None,
) -> bool:
    global _READ_WARNED
    try:
        from utils import humanize_config
        if user_key and character_id:
            cfg = humanize_config.read_humanize(user_key, character_id)
        else:
            cfg = humanize_config.read_humanize()
    except Exception:  # noqa: BLE001
        if not _READ_WARNED:
            _READ_WARNED = True
            logger.debug("拟人度配置不可读 → 主动消息按整段直发（零行为变更）")
        return False
    value = (
        cfg.get("proactive_split")
        if isinstance(cfg, dict)
        else getattr(cfg, "proactive_split", None)
    )
    return bool(value)
def _scope_from(connector: Any, peer: str) -> tuple[str | None, str | None]:
    scope = getattr(connector, "humanize_scope", None)
    if not callable(scope):
        return (None, None)
    try:
        user_key, character_id = scope(peer)
    except Exception as exc:  # noqa: BLE001
        logger.debug("拟人度作用域解析失败，按全局读取: %s", exc)
        return (None, None)
    return (str(user_key or "") or None, str(character_id or "") or None)
def proactive_split_enabled(connector: Any, peer: str) -> bool:
    user_key, character_id = _scope_from(connector, peer)
    return humanize_proactive_split_enabled(user_key, character_id)
def _scoped_split_cap(connector: Any, peer: str) -> int:
    user_key, character_id = _scope_from(connector, peer)
    from utils import humanize_config
    try:
        if user_key and character_id:
            cfg = humanize_config.read_humanize(user_key, character_id)
        else:
            cfg = humanize_config.read_humanize()
        return int(getattr(cfg, "max_segments", humanize_config.MAX_SEGMENTS))
    except Exception:  # noqa: BLE001
        return int(humanize_config.MAX_SEGMENTS)
def segment_sender(connector: Any):
    return getattr(connector, "send_reply_segments", None)
def send_proactive_segmented_result(
    connector: Any, peer: str, msg: str,
) -> tuple[str, list[str]] | None:
    send = segment_sender(connector)
    if send is None:
        return None
    from wechat_direct.wechat_connector import (
        _speaker_reply_hard_limit,
        split_reply_for_wechat,
    )
    lock = getattr(connector, "_peer_lock", None)
    session_key = getattr(connector, "_session_key", None)
    if callable(lock) and callable(session_key):
        with lock(session_key(peer)):
            accepted = send(peer, msg)
    else:
        accepted = send(peer, msg)
    expected = split_reply_for_wechat(
        msg,
        max_segments=_scoped_split_cap(connector, peer),
        hard_limit=_speaker_reply_hard_limit(),
    )
    return str(accepted or ""), expected
def send_proactive_segmented(connector: Any, peer: str, msg: str) -> bool | None:
    result = send_proactive_segmented_result(connector, peer, msg)
    if result is None:
        return None
    accepted, expected = result
    return bool(accepted) and accepted == "\n".join(expected)
def direct_send_proactive_result(
    connector: Any, peer: str, msg: str,
) -> tuple[bool, bool, str]:
    if proactive_split_enabled(connector, peer):
        result = send_proactive_segmented_result(connector, peer, msg)
        if result is not None:
            accepted, expected = result
            return bool(accepted), accepted == "\n".join(expected), str(accepted or "")
    ok = bool(connector.send_text(msg, to_user=peer))
    return ok, ok, (str(msg) if ok else "")
def direct_send_proactive(connector: Any, peer: str, msg: str) -> bool:
    return direct_send_proactive_result(connector, peer, msg)[1]
