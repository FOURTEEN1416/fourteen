from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from utils.local_time import now_local
from utils.reply_mode import REPLY_MODE_NOVEL

logger = logging.getLogger("fallback_lines")
KINDS = ("empty_reply", "timeout", "exception", "rebuttal", "image_unsupported", "voice_unsupported")
_POOLS: dict[str, list[str]] = {
    "empty_reply": [
        "刚才没接上，你再说一句？",
        "诶，刚才那条好像没收到，再发一次？",
        "嗯？你说什么，我这边刚没看清",
        "刚才有点卡，你再说一遍好不好",
    ],
    "timeout": [
        "等我一下，刚才有点卡",
        "不好意思，刚才走神了，你刚说什么？",
        "稍等，我这边反应慢了半拍",
        "刚好像卡住了，你再说一次？",
    ],
    "exception": [
        "刚才好像出问题了，再说一次好吗",
        "嗯？好像没处理好，再发一遍？",
        "抱歉，刚才那下没接住，再来一句",
        "这边刚才乱了一下，你再说说？",
    ],
    "rebuttal": [
        "都第{count}次说没事了…真的没事吗？",
        "你又说没事，这是第{count}次了，跟我说实话好不好",
        "第{count}次了哦，我不信你真的没事",
        "都说了{count}次没事…要不换一句说说？",
    ],
    "image_unsupported": [
        "图片我收到了，不过我这边暂时还看不了图，你打字跟我说说好不好",
    ],
    "voice_unsupported": [
        "语音我收到了，不过这边没听清，你打字跟我说说好不好",
        "刚才那条语音没听清，你再打字说一遍？",
    ],
}
_CHARS_DIR = Path(__file__).resolve().parent.parent / "config" / "characters"
_lock = threading.Lock()
_day_key: str = ""
_used: dict[tuple[str, str], set[str]] = {}
_card_cache: dict[str, dict[str, Any]] = {}
def _local_day() -> str:
    return now_local().strftime("%Y-%m-%d")
def _reset_if_new_day() -> None:
    global _day_key
    day = _local_day()
    if day != _day_key:
        _day_key = day
        _used.clear()
def _load_card(character_id: str | None) -> dict[str, Any]:
    if not character_id:
        return {}
    cid = str(character_id).strip()
    if not cid or cid in ("default", "demo"):
        return {}
    if cid in _card_cache:
        return _card_cache[cid]
    card: dict[str, Any] = {}
    try:
        if _CHARS_DIR.exists():
            direct = _CHARS_DIR / f"{cid}.json"
            if direct.exists():
                with open(direct, encoding="utf-8") as fh:
                    card = json.load(fh) or {}
            else:
                for f in _CHARS_DIR.glob("*.json"):
                    try:
                        with open(f, encoding="utf-8") as fh:
                            data = json.load(fh)
                        if str(data.get("id")) == cid:
                            card = data
                            break
                    except (OSError, json.JSONDecodeError):
                        continue
    except OSError:
        card = {}
    _card_cache[cid] = card
    return card
def _extract_catchphrase(card: dict[str, Any]) -> str:
    cps = card.get("catchphrases") or []
    if isinstance(cps, str):
        cps = [cps]
    for c in cps:
        s = str(c).strip().strip("。！？…")
        if 2 <= len(s) <= 12 and "（" not in s and "(" not in s:
            return s
    return ""
def _character_variants(character_id: str | None, kind: str, count: int | None) -> list[str]:
    card = _load_card(character_id)
    if not card:
        return []
    name = str(card.get("name") or "").strip()
    cp = _extract_catchphrase(card)
    n = count if count is not None else 5
    variants: list[str] = []
    if kind == "rebuttal":
        if cp and name:
            variants.append(f"{cp}…都第{n}次了，你真的没事吗？")
        elif name:
            variants.append(f"都第{n}次说没事了，我是认真的哦")
        else:
            variants.append(f"都第{n}次了，真的没事吗？")
    elif kind == "empty_reply":
        if cp:
            variants.append(f"{cp}，刚才那条没看清，再说一次？")
        elif name:
            variants.append("嗯？刚才没接上，再说一句？")
    elif kind == "timeout":
        if cp:
            variants.append(f"{cp}，我刚有点卡，你再说一次？")
    elif kind == "exception" and name:
        variants.append("刚才好像乱了一下，再说一次好吗？")
    clean = []
    for v in variants:
        v = str(v).strip()
        if not v or "（" in v or "(" in v:
            continue
        clean.append(v)
    return clean
def _novel_variant(kind: str, count: int | None) -> str | None:
    if kind != "rebuttal":
        return None
    n = count if count is not None else 5
    return f"（微微皱眉）都第{n}次说没事了……真的没事吗？"
def get_fallback_line(
    character_id: str | None = None,
    kind: str = "empty_reply",
    reply_mode: str | None = None,
    count: int | None = None,
) -> str:
    if kind not in KINDS:
        kind = "empty_reply"
    with _lock:
        _reset_if_new_day()
        key = (str(character_id or ""), kind)
        used = _used.setdefault(key, set())
        candidates = _character_variants(character_id, kind, count)
        if reply_mode == REPLY_MODE_NOVEL:
            nv = _novel_variant(kind, count)
            if nv:
                candidates = [nv, *candidates]
        for pool_line in _POOLS[kind]:
            line = pool_line.format(count=count if count is not None else 5)
            candidates.append(line)
        if reply_mode != REPLY_MODE_NOVEL:
            candidates = [c for c in candidates if "（" not in c and "(" not in c]
        for c in candidates:
            if c and c not in used:
                used.add(c)
                return c
        fallback = candidates[0] if candidates else _POOLS["empty_reply"][0]
        return fallback
def all_pool_lines(count_values: range | list[int] | None = None) -> set[str]:
    counts = list(count_values) if count_values is not None else list(range(1, 21))
    out: set[str] = set()
    for lines in _POOLS.values():
        for line in lines:
            if "{count}" in line:
                for c in counts:
                    out.add(line.format(count=c))
            else:
                out.add(line)
    out.update(
        {
            "抱歉，处理超时，请稍后重试",
            "（消息处理异常，请稍后重试）",
            "（处理消息时出现异常, 请稍后重试）",
        }
    )
    return out
FALLBACK_POOL_LINES: frozenset[str] = frozenset(all_pool_lines())
def _gateway_sentinels() -> tuple[str, ...]:
    try:
        from llm_provider.multi_provider_gateway import _ERROR_SENTINELS
        return tuple(_ERROR_SENTINELS)
    except Exception:  # noqa: BLE001
        return ("所有 LLM 提供商均不可用", "未生成角色回复", "模型请求失败")
_SYSTEM_MARKERS_CORE = (
    "处理超时",
    "消息处理异常",
    "处理消息时出现异常",
    "请稍后重试",
    "所有 LLM 提供商均不可用",
    "未生成角色回复",
    "模型请求失败",
)
_GATEWAY_SENTINELS_CACHE: tuple[str, ...] | None = None
def _system_markers() -> tuple[str, ...]:
    global _GATEWAY_SENTINELS_CACHE
    if _GATEWAY_SENTINELS_CACHE is None:
        _GATEWAY_SENTINELS_CACHE = _gateway_sentinels()
    return _SYSTEM_MARKERS_CORE + _GATEWAY_SENTINELS_CACHE
_SYSTEMISH = (
    "再说一次",
    "再说一句",
    "再说一遍",
    "再发一次",
    "再发一遍",
    "再来一句",
    "没接上",
    "没收到",
    "没看清",
    "没接住",
    "反应慢了半拍",
    "走神了",
    "有点卡",
    "好像乱了一下",
    "好像出问题了",
    "好像没处理好",
)
def is_system_fallback_line(reply: str | None) -> bool:
    text = (reply or "").strip()
    if not text:
        return True
    if any(m in text for m in _system_markers()):
        return True
    if text in FALLBACK_POOL_LINES:
        return True
    return len(text) <= 40 and "没事" not in text and any(s in text for s in _SYSTEMISH)
def is_machine_sentinel_line(reply: str | None) -> bool:
    text = (reply or "").strip()
    if not text:
        return True
    if any(m in text for m in _system_markers()):
        return True
    return text in FALLBACK_POOL_LINES
def reset_daily_dedup() -> None:
    global _day_key
    with _lock:
        _day_key = ""
        _used.clear()
        _card_cache.clear()
def inject_rebuttal_constraint(system_prompt: str, count: int) -> str:
    n = int(count) if count else 5
    block = (
        "\n\n# 情绪关切约束（本轮生效）\n"
        f"用户已经连续 {n} 次用「没事/还行」之类的敷衍词回避真实情绪。\n"
        "你可以在保持角色口吻的前提下，温柔但坚定地追问真实状态；"
        "不要使用客服腔，不要写死系统提示，不要输出括号动作。"
    )
    if not system_prompt:
        return block.strip()
    return f"{system_prompt}{block}"
