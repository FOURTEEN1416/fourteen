from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from utils import json_state
from utils.local_time import now_local
from utils.project_paths import project_path

logger = logging.getLogger("utils.important_dates")
_PATH = project_path("data", "important_dates.json")
def load_dates(character_id: str) -> list[dict[str, Any]]:
    data = json_state.read_json(_PATH, default={})
    return data.get(character_id, [])
def save_dates(character_id: str, dates: list[dict[str, Any]]) -> None:
    clean = [
        {"name": str(d.get("name", ""))[:40], "date": str(d.get("date", ""))[:10], "kind": str(d.get("kind", "custom"))}
        for d in dates
        if d.get("name") and d.get("date")
    ]
    def _mutate(data: dict) -> None:
        if clean:
            data[character_id] = clean
        else:
            data.pop(character_id, None)
    try:
        json_state.update_json(_PATH, _mutate)
    except Exception as e:
        logger.warning("保存重要日期失败: %s", e)
        raise
def check_today(character_id: str, today: datetime | None = None) -> list[dict[str, Any]]:
    now = today or now_local()
    mmdd = now.strftime("%m-%d")
    hits = []
    for d in load_dates(character_id):
        raw = d.get("date", "")
        if raw[-5:] == mmdd:
            hits.append(d)
    return hits
_LUNAR_MARKERS = ("腊", "冬月", "正月", "初", "廿", "闰")
_LUNAR_MONTH_CN = {"正": 1, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
                   "七": 7, "八": 8, "九": 9, "十": 10, "冬": 11, "腊": 12}
_CN_DAY_DIGIT = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
                 "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_CN_MONTH = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
             "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}
def _parse_lunar_day_cn(text: str) -> int | None:
    t = str(text or "").strip()
    if not t:
        return None
    if t.startswith("初"):
        d = _CN_DAY_DIGIT.get(t[1:])
        return d if d and 1 <= d <= 10 else None
    if "廿" in t:
        tail = t.replace("廿", "")
        if not tail:
            return 20
        d = _CN_DAY_DIGIT.get(tail)
        return 20 + d if d else None
    if "十" in t:
        head, _, tail = t.partition("十")
        h = _CN_DAY_DIGIT.get(head) if head else 1
        if h is None:
            return None
        tt = _CN_DAY_DIGIT.get(tail) if tail else 0
        return h * 10 + tt
    return _CN_DAY_DIGIT.get(t)
def parse_lunar_birthday_hint(text: str) -> tuple[int, int, bool] | None:
    import re
    s = str(text or "").strip()
    if not s or not any(m in s for m in _LUNAR_MARKERS):
        return None
    leap = "闰" in s
    if leap:
        s = s.replace("闰", "")
    m = re.search(r"([正一二三四五六七八九十冬腊])月", s)
    if not m:
        return None
    month = _LUNAR_MONTH_CN.get(m.group(1))
    if not month:
        return None
    rest = s[m.end():].strip()
    d = re.match(r"([初一二三四五六七八九十廿]{1,3})", rest)
    if not d:
        return None
    day = _parse_lunar_day_cn(d.group(1))
    if not day or not 1 <= day <= 30:
        return None
    return (month, day, leap)
def lunar_birthday_matches(text: str, today: datetime) -> bool:
    parsed = parse_lunar_birthday_hint(text)
    if not parsed:
        return False
    lm, ld, leap = parsed
    try:
        from lunarcalendar import Converter, Solar
        lunar = Converter.Solar2Lunar(Solar(today.year, today.month, today.day))
    except Exception as e:  # noqa: BLE001
        logger.warning("农历换算不可用，跳过农历生日匹配: %s", e)
        return False
    if bool(lunar.isleap) != leap:
        return False
    return int(lunar.month) == lm and int(lunar.day) == ld
def parse_birthday_hint(text: str) -> str | None:
    import re
    s = str(text or "").strip()
    if not s:
        return None
    if any(m in s for m in _LUNAR_MARKERS):
        return None
    def _valid(month: int, day: int) -> str | None:
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"{month:02d}-{day:02d}"
        return None
    m = re.fullmatch(r"\d{4}[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        return _valid(int(m.group(1)), int(m.group(2)))
    m = re.fullmatch(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", s)
    if m:
        return _valid(int(m.group(1)), int(m.group(2)))
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})", s)
    if m:
        return _valid(int(m.group(1)), int(m.group(2)))
    m = re.fullmatch(r"([一二三四五六七八九十]{1,2})月([一二三四五六七八九十]{1,3})日?", s)
    if m:
        month = _CN_MONTH.get(m.group(1))
        day_text = m.group(2)
        day: int | None = None
        if day_text.isdigit():
            day = int(day_text)
        elif day_text == "十":
            day = 10
        elif day_text.startswith("十"):
            tail = _CN_MONTH.get(day_text[1:])
            day = 10 + tail if tail else None
        elif "十" in day_text:
            head, _, tail = day_text.partition("十")
            h, t = _CN_MONTH.get(head), _CN_MONTH.get(tail) if tail else 0
            day = h * 10 + (t or 0) if h else None
        else:
            day = _CN_MONTH.get(day_text)
        if month and day:
            return _valid(month, day)
    return None
