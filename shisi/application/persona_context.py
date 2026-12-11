from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger("shisi.application.persona_context")
_PERSONA_HINT_MAX_CHARS = 1200
_MES_EXAMPLE_MAX_CHARS = 600
_CREATOR_NOTES_MAX_CHARS = 400
def _characters_dir(root: Path | None) -> Path:
    if root is not None:
        return Path(root)
    from utils.project_paths import project_path
    return Path(project_path("config", "characters"))
def _read_card_json(path: Path | None) -> dict | None:
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None
def resolve_card_path(
    character_id: str,
    *,
    match_name: bool = False,
    root: Path | None = None,
) -> Path | None:
    cid = str(character_id or "")
    base = _characters_dir(root)
    direct_path = base / f"{cid}.json"
    if direct_path.exists():
        return direct_path
    if not base.exists():
        return None
    try:
        candidates = sorted(base.glob("*.json"))
    except OSError:
        return None
    for f in candidates:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, dict):
            continue
        if str(data.get("id") or "") == cid:
            return f
        if match_name and str(data.get("name") or "") == cid:
            return f
    return None
def load_raw_card(
    character_id: str,
    *,
    match_name: bool = False,
    root: Path | None = None,
    path: Path | None = None,
    fallback_on_invalid: bool = False,
) -> tuple[dict | None, Path | None]:
    target = Path(path) if path is not None else resolve_card_path(
        character_id, match_name=match_name, root=root,
    )
    data = _read_card_json(target)
    if data is not None:
        return data, target
    if not fallback_on_invalid:
        return None, None
    cid = str(character_id or "")
    base = _characters_dir(root)
    if not base.exists():
        return None, None
    try:
        candidates = sorted(base.glob("*.json"))
    except OSError:
        return None, None
    for f in candidates:
        if target is not None and f == target:
            continue
        candidate = _read_card_json(f)
        if candidate is None:
            continue
        if str(candidate.get("id") or "") == cid:
            return candidate, f
        if match_name and str(candidate.get("name") or "") == cid:
            return candidate, f
    return None, None
def strip_stage_directions_if_immersive(
    text: str, user_key: str | None = None, character_id: str | None = None,
) -> str:
    raw = str(text or "")
    if not raw:
        return ""
    try:
        from utils.reply_mode import (
            REPLY_MODE_IMMERSIVE,
            read_reply_mode,
            strip_stage_directions,
        )
        if read_reply_mode(user_key, character_id) != REPLY_MODE_IMMERSIVE:
            return raw
        return strip_stage_directions(raw)
    except Exception as e:  # noqa: BLE001
        logger.debug("_strip_stage_directions_if_immersive failed: %s", e)
        return raw
def render_persona_hint(character_id: str, user_key: str | None = None) -> str:
    cid = str(character_id or "").strip()
    if not cid:
        return ""
    try:
        from utils.project_paths import project_path
        if cid in ("default", "demo"):
            return _persona_from_yaml(project_path("config", "persona.yaml"), user_key, cid)
        return _persona_from_card(project_path("config", "characters"), cid, user_key)
    except Exception as e:  # noqa: BLE001
        logger.debug("render_persona_hint failed cid=%s: %s", cid, e)
        return ""
def _persona_from_yaml(path, user_key: str | None = None, character_id: str = "default") -> str:
    from pathlib import Path
    p = Path(path)
    if not p.exists():
        return ""
    import yaml
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        return ""
    name = str(data.get("name") or "").strip() or "十四"
    desc = strip_stage_directions_if_immersive(
        str(data.get("description") or "").strip(), user_key, character_id
    )
    notes = str(data.get("creator_notes") or "")
    segments = [f"角色：{name}"]
    if desc:
        segments.append(desc)
    idx = notes.find("## 通用禁令")
    if idx >= 0:
        bans = strip_stage_directions_if_immersive(
            notes[idx:].strip(), user_key, character_id
        )
        if bans:
            segments.append(bans)
    hint = "\n\n".join(s for s in segments if s).strip()
    return hint[:_PERSONA_HINT_MAX_CHARS]
def _persona_from_card(root, cid: str, user_key: str | None = None) -> str:
    d, _path = load_raw_card(cid, match_name=True, root=Path(root))
    if d is None:
        return ""
    name = str(d.get("name") or cid)
    segments: list[str] = [f"角色：{name}"]
    desc = str(d.get("description") or "").strip()
    if desc:
        segments.append(f"【角色设定】\n{desc}")
    personality = str(d.get("personality_text") or "").strip()
    if personality:
        segments.append(f"【性格】\n{personality}")
    style = str(d.get("speaking_style") or "").strip()
    if style:
        segments.append(f"【说话风格】\n{style}")
    mes = strip_stage_directions_if_immersive(
        str(d.get("mes_example") or "").strip(), user_key, cid
    )
    if mes:
        segments.append(f"【回复示例】\n{mes[:_MES_EXAMPLE_MAX_CHARS]}")
    notes = strip_stage_directions_if_immersive(
        str(d.get("creator_notes") or "").strip(), user_key, cid
    )
    if notes:
        segments.append(f"【扮演规则】\n{notes[:_CREATOR_NOTES_MAX_CHARS]}")
    hint = "\n\n".join(s for s in segments if s).strip()
    return hint[:_PERSONA_HINT_MAX_CHARS]
