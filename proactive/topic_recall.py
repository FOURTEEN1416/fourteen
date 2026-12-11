from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from proactive.post_draft_judge import read_judge_config
from utils import topic_state

logger = logging.getLogger("proactive.topic_recall")
@dataclass(frozen=True)
class TopicRecall:
    items: tuple[dict[str, Any], ...] = ()
    keywords: tuple[str, ...] = ()
    judge_context: str = ""
def build_topic_recall(
    session_key: str,
    character_id: str = "default",
    *,
    quiet_hours: tuple[int, int] | None = None,
    now: Any | None = None,
    judge_available: bool = False,
) -> TopicRecall:
    judge_enabled, _timeout = read_judge_config()
    if not judge_enabled or not judge_available:
        return TopicRecall()
    try:
        items = topic_state.select_proactive_recall(
            session_key,
            character_id,
            now=now,
            quiet_hours=quiet_hours,
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("[topic_recall][step=select] degraded=%s", type(e).__name__)
        return TopicRecall()
    if not items:
        return TopicRecall()
    judge: list[str] = []
    keywords: list[str] = []
    try:
        from utils.topic_state import _sanitize_topic_text as _clean_topic
    except Exception:  # noqa: BLE001
        def _clean_topic(value: Any, limit: int) -> str:
            return str(value or "").strip()[:limit]
    kept: list[dict[str, Any]] = []
    for item in items[:2]:
        title = _clean_topic(item.get("title"), 40)
        if not title:
            continue
        anchors = [
            cleaned for cleaned in (
                _clean_topic(a, 40) for a in (item.get("anchors") or [])
            ) if cleaned
        ]
        anchor = anchors[0] if anchors else ""
        age = float(item.get("age_hours") or 0.0)
        judge.append(f"{title}（约 {age:.1f} 小时前）")
        keywords.extend([title, anchor])
        safe_item = dict(item)
        safe_item["title"] = title
        safe_item["anchors"] = anchors
        kept.append(safe_item)
    return TopicRecall(
        keywords=tuple(k for k in keywords if len(k) >= 2),
        items=tuple(kept),
        judge_context="；".join(judge),
    )
