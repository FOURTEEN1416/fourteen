from __future__ import annotations

import re
from typing import Any


def sanitize_character_name(name: str) -> str:
    if not isinstance(name, str):
        name = str(name) if name is not None else ""
    cleaned = name.strip().removesuffix(".json").strip()
    cleaned = re.sub(r"^[Pp]ersona_\s*", "", cleaned)
    cleaned = re.sub(r"^[（(]人设[)）]\s*", "", cleaned)
    cleaned = re.sub(r"[（(][^）)]*(?:by|BY|定制|作者|著)[^）)]*[）)]", "", cleaned)
    cleaned = re.sub(r"[（(]\s*\d+\s*[）)]", "", cleaned)
    cleaned = re.sub(r"[（(]\s*(?:正常|学校|女友|旅游|定制|by|BY|作者|著)\s*[）)]", "", cleaned)
    cleaned = re.sub(
        r"[（(][^）)]{2,}?[）)]",
        "",
        cleaned,
    )
    cleaned = re.sub(r"听得见|银子著|银子|BY诗|by诗", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[-_–—]\s*(?:作者|著|by|BY|银子|听得见|诗)\S*$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[_-]\d{13,15}$", "", cleaned)
    cleaned = re.sub(r"^[\s：:·•\-–—_]+", "", cleaned)
    cleaned = re.sub(r"[\s：:·•\-–—_]+$", "", cleaned)
    cleaned = re.sub(r"[\s_–—]+", " ", cleaned).strip()
    return cleaned or name.strip().removesuffix(".json").strip() or "未命名角色"
_AUTHOR_KEYWORDS = [
    "定制", "作者", "著", "听得见", "银子", "银子著", "BY诗", "by诗",
]
def sanitize_character_text(text: str) -> str:
    if not isinstance(text, str):
        text = str(text) if text is not None else ""
    text = re.sub(r"[（(][^）)]*(?:by|BY|定制|作者|著|听得见|银子|BY诗|by诗)[^）)]*[）)]", "", text)
    text = re.sub(r"[-_–—\s]*(?:作者|著|by|BY|银子|听得见|诗)\S*$", "", text, flags=re.IGNORECASE)
    pattern = "|".join(re.escape(k) for k in _AUTHOR_KEYWORDS)
    text = re.sub(pattern, "", text, flags=re.IGNORECASE)
    text = re.sub(r"\(\s*\)|（\s*）", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return text
MAX_BEHAVIOR_PATTERNS = 7
MAX_BEHAVIOR_TRIGGER_CHARS = 12
MAX_BEHAVIOR_TEXT_CHARS = 16
MAX_BEHAVIOR_WHY_CHARS = 6
HONESTY_BOUNDARY_MAX_CHARS = 60
BEHAVIOR_SECTION_MAX_CHARS = 400
BEHAVIOR_SECTION_HEADER = "# 行为规则（一贯反应倾向，不是台词模板）"
BEHAVIOR_SECTION_GUARDRAIL = "只判断怎么做，不要念出来"
BEHAVIOR_BOUNDARY_PREFIX = "边界："
_INLINE_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_INLINE_UNSAFE_RE = re.compile(
    r"<\s*/?\s*script[^>]*>|<\s*/?\s*iframe[^>]*>|javascript\s*:|on\w+\s*=",
    re.IGNORECASE,
)
_INLINE_TRAILING_RE = re.compile(r"[\s，,、；;：:。\.\-—]+$")
def _coerce_inline_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple, set)):
        return "；".join(str(item).strip() for item in value if str(item).strip())
    if isinstance(value, dict):
        return "；".join(str(item).strip() for item in value.values() if str(item).strip())
    return str(value)
def _clean_inline(value: Any, limit: int) -> str:
    text = _coerce_inline_text(value)
    text = _INLINE_CONTROL_RE.sub(" ", text)
    text = _INLINE_UNSAFE_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    if limit > 0 and len(text) > limit:
        text = _INLINE_TRAILING_RE.sub("", text[:limit].rstrip())
    return text
def sanitize_honesty_boundary(raw: Any) -> str:
    if raw is None or raw == "" or raw == [] or raw == {}:
        return ""
    return _clean_inline(raw, HONESTY_BOUNDARY_MAX_CHARS)
def _behavior_pattern_from_string(value: Any) -> dict[str, str] | None:
    text = _coerce_inline_text(value)
    if not text.strip():
        return None
    parts = [part.strip() for part in text.replace("->", "→").split("→")]
    if len(parts) == 1:
        trigger, behavior, rest = "", parts[0], []
    elif len(parts) == 2:
        trigger, behavior, rest = parts[0], parts[1], []
    else:
        trigger, behavior, rest = parts[0], parts[1], parts[2:]
    why = "；".join(part for part in rest if part)
    trigger_clean = _clean_inline(trigger, MAX_BEHAVIOR_TRIGGER_CHARS)
    behavior_clean = _clean_inline(behavior, MAX_BEHAVIOR_TEXT_CHARS)
    why_clean = _clean_inline(why, MAX_BEHAVIOR_WHY_CHARS)
    if not behavior_clean:
        return None
    return {"trigger": trigger_clean, "behavior": behavior_clean, "why": why_clean}
def _behavior_pattern_from_dict(value: dict[str, Any]) -> dict[str, str] | None:
    behavior_clean = _clean_inline(value.get("behavior"), MAX_BEHAVIOR_TEXT_CHARS)
    if not behavior_clean:
        return None
    return {
        "trigger": _clean_inline(value.get("trigger"), MAX_BEHAVIOR_TRIGGER_CHARS),
        "behavior": behavior_clean,
        "why": _clean_inline(value.get("why"), MAX_BEHAVIOR_WHY_CHARS),
    }
def normalize_behavior_patterns(raw: Any) -> list[dict[str, str]]:
    if raw is None or raw == "" or raw == [] or raw == {}:
        return []
    items: list[Any]
    if isinstance(raw, dict):
        nested = next(
            (raw[key] for key in ("patterns", "rules", "items")
             if isinstance(raw.get(key), (list, tuple))),
            None,
        )
        items = list(nested) if nested is not None else [raw]
    elif isinstance(raw, str):
        items = [line for line in raw.splitlines() if line.strip()]
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        items = [raw]
    out: list[dict[str, str]] = []
    for item in items:
        pattern = (
            _behavior_pattern_from_dict(item)
            if isinstance(item, dict)
            else _behavior_pattern_from_string(item)
        )
        if pattern:
            out.append(pattern)
        if len(out) >= MAX_BEHAVIOR_PATTERNS:
            break
    return out
def _format_behavior_line(pattern: dict[str, str]) -> str:
    trigger = pattern.get("trigger", "")
    behavior = pattern.get("behavior", "")
    why = pattern.get("why", "")
    if trigger and why:
        return f"- {trigger} → {behavior}（{why}）"
    if trigger:
        return f"- {trigger} → {behavior}"
    if why:
        return f"- {behavior}（{why}）"
    return f"- {behavior}"
def render_behavior_section(
    patterns: Any = None, honesty_boundary: Any = "",
) -> str:
    items = normalize_behavior_patterns(patterns)
    boundary = sanitize_honesty_boundary(honesty_boundary)
    if not items and not boundary:
        return ""
    lines = [BEHAVIOR_SECTION_HEADER, BEHAVIOR_SECTION_GUARDRAIL]
    if boundary:
        lines.append(f"{BEHAVIOR_BOUNDARY_PREFIX}{boundary}")
    lines.extend(_format_behavior_line(item) for item in items)
    section = "\n".join(lines)
    if len(section) <= BEHAVIOR_SECTION_MAX_CHARS:
        return section
    head_len = 2 + (1 if boundary else 0)
    kept = lines[:head_len]
    for extra in lines[head_len:]:
        if len("\n".join([*kept, extra])) > BEHAVIOR_SECTION_MAX_CHARS:
            break
        kept.append(extra)
    return "\n".join(kept)
def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
def _safe_float_dict(value: Any) -> dict[str, float] | None:
    if not isinstance(value, dict):
        return None
    result: dict[str, float] = {}
    for k, v in value.items():
        f = _as_float(v)
        if f is None:
            return None
        result[str(k)] = f
    return result
def _split_numeric_mapping(value: Any) -> tuple[dict[str, float], list[str]]:
    if isinstance(value, str):
        return {}, [value] if value.strip() else []
    if not isinstance(value, dict):
        return {}, [str(value)] if str(value).strip() else []
    numeric: dict[str, float] = {}
    prose: list[str] = []
    for k, v in value.items():
        f = _as_float(v)
        if f is None:
            if isinstance(v, (list, tuple)):
                prose.extend(str(item) for item in v if str(item).strip())
            elif v not in (None, ""):
                prose.append(f"{k}：{v}")
        else:
            numeric[str(k)] = f
    return numeric, prose
def _flatten_text_prose(parts: list[Any]) -> str:
    seen: set[str] = set()
    out: list[str] = []
    for part in parts:
        text = str(part).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return "，".join(out)
def _make_prompts_writer(
    data: dict[str, Any],
    top_data: dict[str, Any],
    prompts: dict[str, Any],
    key: str,
    block: dict[str, Any],
    nested: dict[str, Any],
):
    def _sync(canonical: dict[str, Any]) -> Any:
        merged = {**nested, **canonical}
        new_prompts = {**prompts, key: {**block, "data": merged}}
        return {**data, "data": {**top_data, "prompts": new_prompts}}
    return _sync
def _resolve_source(data: dict[str, Any]) -> tuple[dict[str, Any], Any]:
    top_data = data.get("data")
    if isinstance(top_data, dict):
        prompts = top_data.get("prompts")
        if isinstance(prompts, dict):
            for key, block in prompts.items():
                if isinstance(block, dict):
                    nested = block.get("data")
                    if isinstance(nested, dict) and nested.get("name"):
                        return nested, _make_prompts_writer(
                            data, top_data, prompts, key, block, nested
                        )
        if top_data.get("name"):
            def _sync_b(canonical: dict[str, Any]) -> Any:
                return {**data, "data": {**top_data, **canonical}}
            return top_data, _sync_b
    return data, None
def _pick(src: dict[str, Any], top: dict[str, Any], key: str) -> Any:
    value = top.get(key)
    if value not in (None, "", {}, []):
        return value
    return src.get(key)
def _normalize_numeric_field(
    raw: Any, explicit_text: str,
) -> tuple[dict[str, float], str]:
    if raw in (None, "", {}, []):
        return {}, explicit_text
    numeric, prose = _split_numeric_mapping(raw)
    merged = sanitize_character_text(_flatten_text_prose([explicit_text, *prose]))
    return numeric, merged or explicit_text
def normalize_character_card(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        data = {}
    src, sync = _resolve_source(data)
    top = data
    raw_name = _pick(src, top, "name") or ""
    name = sanitize_character_name(str(raw_name))
    description = sanitize_character_text(
        _pick(src, top, "description") or _pick(src, top, "creator_notes") or ""
    )
    creator_notes = sanitize_character_text(_pick(src, top, "creator_notes"))
    if creator_notes == description:
        creator_notes = ""
    scenario = sanitize_character_text(
        _pick(src, top, "scenario") or _pick(src, top, "world_scenario")
    )
    first_mes = sanitize_character_text(_pick(src, top, "first_mes"))
    mes_example = str(_pick(src, top, "mes_example") or "").strip()
    explicit_personality_text = sanitize_character_text(_pick(src, top, "personality_text"))
    personality, personality_text = _normalize_numeric_field(
        _pick(src, top, "personality"), explicit_personality_text
    )
    explicit_style_text = sanitize_character_text(_pick(src, top, "speaking_style_text"))
    raw_style = _pick(src, top, "speaking_style")
    catchphrases: list[Any] = []
    style_for_numeric: Any = raw_style
    if isinstance(raw_style, dict):
        catchphrases = list(raw_style.get("catchphrases") or [])
        style_for_numeric = {k: v for k, v in raw_style.items() if k != "catchphrases"}
    speaking_style, speaking_style_text = _normalize_numeric_field(
        style_for_numeric, explicit_style_text
    )
    if not catchphrases:
        catchphrases = _pick(src, top, "catchphrases") or []
    if isinstance(catchphrases, str):
        catchphrases = [catchphrases]
    catchphrases = [sanitize_character_text(str(c)) for c in catchphrases if c][:8]
    core_anchors = _pick(src, top, "core_anchors") or _pick(src, top, "tags") or []
    if isinstance(core_anchors, str):
        core_anchors = [core_anchors]
    core_anchors = [sanitize_character_text(str(a)) for a in core_anchors if a][:8]
    if not core_anchors and personality_text:
        for sep in ["、", "，", ",", "；", ";", " "]:
            if sep in personality_text:
                parts = [p.strip() for p in personality_text.split(sep) if len(p.strip()) > 1]
                if len(parts) >= 2:
                    core_anchors = [sanitize_character_text(p) for p in parts[:8]]
                    break
    canonical: dict[str, Any] = {
        "name": name,
        "description": description,
        "creator_notes": creator_notes,
        "personality": personality,
        "personality_text": personality_text,
        "speaking_style": speaking_style,
        "speaking_style_text": speaking_style_text,
        "catchphrases": catchphrases,
        "core_anchors": core_anchors,
        "scenario": scenario,
        "first_mes": first_mes,
        "mes_example": mes_example,
        "behavior_patterns": normalize_behavior_patterns(
            _pick(src, top, "behavior_patterns")
        ),
        "honesty_boundary": sanitize_honesty_boundary(
            _pick(src, top, "honesty_boundary")
        ),
    }
    base = sync(dict(canonical)) if sync is not None else {**top}
    normalized: dict[str, Any] = {**base, **canonical}
    for key in ("creator_notes", "personality_text", "speaking_style_text",
                "catchphrases", "scenario", "first_mes", "mes_example",
                "behavior_patterns", "honesty_boundary"):
        if not normalized.get(key):
            normalized.pop(key, None)
    return normalized
_UNOWNED_MARKERS = {"", "default", "system"}
def card_owner_key(card: dict[str, Any]) -> str:
    owner = str(card.get("user_id") or "").strip()
    return "" if owner in _UNOWNED_MARKERS else owner
