from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

HOOKS_SECTION_TITLE = "【现在真正值得你接话的事】"
_HOOKS_MAX_CHARS = 600
_FACT_MAX_AGE_DAYS = 7
_REMINDER_HORIZON_HOURS = 48
_HOT_TOPICS_MAX = 3
_HOT_TOPICS_PATH = "data/hot_topics.json"
_KEYWORD_MIN_CHARS = 4
@dataclass
class LiveHooks:
    section: str = ""
    keywords: list[str] = field(default_factory=list)
    def __bool__(self) -> bool:
        return bool(self.section)
def _clip(text: str, n: int) -> str:
    t = str(text or "").strip()
    return t[:n] + ("…" if len(t) > n else "")
def _structured(memory: Any) -> Any | None:
    if memory is None:
        return None
    direct = getattr(memory, "get_pending_reminders", None)
    if callable(direct):
        return memory
    pipeline = getattr(memory, "_pipeline", None)
    sm = getattr(pipeline, "sm", None)
    if sm is not None and callable(getattr(sm, "get_pending_reminders", None)):
        return sm
    if pipeline is not None and callable(getattr(pipeline, "get_pending_reminders", None)):
        return pipeline
    return None
def _parse_dt(value: Any) -> Any | None:
    from datetime import datetime
    if value is None:
        return None
    s = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None
def _load_hot_topics() -> list[str]:
    try:
        from utils.project_paths import project_path
        path = project_path(_HOT_TOPICS_PATH)
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return []
        now = time.time()
        titles: list[str] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            exp = it.get("expires_at")
            if exp and float(exp) < now:
                continue
            title = str(it.get("title") or "").strip()
            if title:
                titles.append(title)
            if len(titles) >= _HOT_TOPICS_MAX:
                break
        return titles
    except Exception:  # noqa: BLE001
        return []
def load_live_hooks(session_key: str, memory: Any = None) -> LiveHooks:
    from utils.local_time import now_local
    lines: list[str] = []
    keywords: list[str] = []
    sm = _structured(memory)
    now = now_local().replace(tzinfo=None)
    if sm is not None and session_key:
        try:
            intent = sm.get_active_pending_intent(session_key)
            if intent:
                q = str(intent.get("last_question") or "").strip()
                if q:
                    lines.append(
                        f"你之前问 TA「{_clip(q, 30)}」，TA 还没答复——"
                        "可以自然地追问或换个问法"
                    )
                    keywords.append(_clip(q, 10))
        except Exception:  # noqa: BLE001
            pass
        try:
            rows = sm.get_pending_reminders(session_key) or []
            for r in rows[:3]:
                content = str(r.get("content") or "").strip()
                if not content:
                    continue
                dt = _parse_dt(r.get("trigger_time"))
                if dt is None:
                    lines.append(f"TA 托你「{_clip(content, 30)}」（时间未定）")
                    keywords.append(_clip(content, 10))
                    continue
                hours = (dt - now).total_seconds() / 3600.0
                if hours < -1 or hours > _REMINDER_HORIZON_HOURS:
                    continue
                if hours >= 1:
                    lines.append(
                        f"TA 托你「{_clip(content, 30)}」（约 {int(hours)} 小时后到点）"
                    )
                elif hours >= 0:
                    lines.append(
                        f"TA 托你「{_clip(content, 30)}」（快到这个点了）"
                    )
                else:
                    lines.append(
                        f"TA 托你「{_clip(content, 30)}」（已经过了这个点，可以问问情况）"
                    )
                keywords.append(_clip(content, 10))
        except Exception:  # noqa: BLE001
            pass
        try:
            facts = sm.get_facts(category="commitment", user_key=session_key, limit=3) or []
            cutoff = now - timedelta(days=_FACT_MAX_AGE_DAYS)
            for f in facts:
                text = str(f.get("fact") or "").strip()
                if not text:
                    continue
                from utils.local_time import beijing_wall
                updated = beijing_wall(f.get("updated_at"))
                if updated is not None and updated < cutoff:
                    continue
                lines.append(f"TA 说过「{_clip(text, 36)}」——还没下文，可以问问进展")
                keywords.append(_clip(text, 10))
        except Exception:  # noqa: BLE001
            pass
    topics = _load_hot_topics()
    if topics:
        lines.append("近日热点（公共谈资，别整段照读）：" + " / ".join(topics))
        keywords.extend(topics)
    if not lines:
        return LiveHooks()
    body = "\n".join(f"- {line}" for line in lines)
    section = (
        f"{HOOKS_SECTION_TITLE}（每条都是真事，选一个由头开口；"
        f"禁止没由头的问候）\n{body}"
    )
    if len(section) > _HOOKS_MAX_CHARS:
        section = section[:_HOOKS_MAX_CHARS]
    kw = [k for k in keywords if len(k) >= _KEYWORD_MIN_CHARS][:12]
    return LiveHooks(section=section, keywords=kw)
