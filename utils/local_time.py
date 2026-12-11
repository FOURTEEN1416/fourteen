from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

_UTC8_OFFSET_SECONDS = 8 * 3600
_UTC8_TOLERANCE_SECONDS = 3600
_BEIJING = timezone(timedelta(hours=8))
def now_local() -> datetime:
    offset_sec = (
        -time.altzone if time.daylight and time.localtime().tm_isdst else -time.timezone
    )
    if abs(offset_sec - _UTC8_OFFSET_SECONDS) > _UTC8_TOLERANCE_SECONDS:
        return datetime.now(tz=timezone.utc).astimezone(_BEIJING)
    return datetime.now()
def now_utc_naive() -> datetime:
    return datetime.now(tz=timezone.utc).replace(tzinfo=None)
def to_utc_naive(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value
def local_naive_to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=_BEIJING)
    return value.astimezone(timezone.utc).replace(tzinfo=None)
def utc_to_local_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(_BEIJING).replace(tzinfo=None)
def local_text_to_utc_text(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    for fmt in (_SQLITE_TS_FMT, "%Y-%m-%d %H:%M"):
        try:
            local_dt = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return local_naive_to_utc(local_dt).strftime(_SQLITE_TS_FMT)
    return raw
def utc_text_to_local_text(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        utc_dt = datetime.strptime(raw, _SQLITE_TS_FMT)
    except ValueError:
        return raw
    return utc_to_local_naive(utc_dt).strftime(_SQLITE_TS_FMT)
def parse_storage_ts(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return to_utc_naive(value)
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        for fmt in (_SQLITE_TS_FMT, "%Y-%m-%d %H:%M"):
            try:
                parsed = datetime.strptime(raw, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    return to_utc_naive(parsed)
def to_api_utc(value: object) -> str | None:
    parsed = parse_storage_ts(value)
    if parsed is None:
        return None
    return parsed.replace(microsecond=0).isoformat() + "+00:00"
_SQLITE_TS_FMT = "%Y-%m-%d %H:%M:%S"
def _current_utc_offset() -> timedelta:
    local = now_local()
    if local.tzinfo is not None:
        return local.utcoffset() or timedelta(0)
    utc_naive = datetime.now(tz=timezone.utc).replace(tzinfo=None)
    return local - utc_naive
def local_day_utc_bounds(now: datetime | None = None) -> tuple[str, str]:
    local = now if now is not None else now_local()
    offset = _current_utc_offset()
    wall = local.replace(tzinfo=None)
    start = wall.replace(hour=0, minute=0, second=0, microsecond=0)
    return (
        (start - offset).strftime(_SQLITE_TS_FMT),
        (start + timedelta(days=1) - offset).strftime(_SQLITE_TS_FMT),
    )
_WEEKDAY_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
def weekday_cn(wall: datetime) -> str:
    return _WEEKDAY_CN[wall.weekday()]
def parse_db_timestamp(value: object) -> datetime | None:
    s = str(value or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        try:
            dt = datetime.strptime(s, _SQLITE_TS_FMT)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt
def beijing_wall(value: object) -> datetime | None:
    dt = parse_db_timestamp(value)
    if dt is None:
        return None
    return dt.astimezone(_BEIJING).replace(tzinfo=None)
def _wall_clock(now: datetime | None) -> datetime:
    local = now if now is not None else now_local()
    if local.tzinfo is not None:
        return local.astimezone(_BEIJING).replace(tzinfo=None)
    return local
def humanize_gap_cn(seconds: float) -> str:
    secs = max(0.0, float(seconds))
    if secs < 60:
        return "不到 1 分钟"
    if secs < 3600:
        return f"{int(secs // 60)} 分钟"
    if secs < 48 * 3600:
        half_hours = round(secs / 1800.0) / 2.0
        text = f"{half_hours:.1f}".rstrip("0").rstrip(".")
        return f"{text} 小时"
    return f"{int(secs // 86400)} 天"
TIME_REASONING_GUIDE = (
    "- 历史里用户提到的钟点/日期是用户叙述的事件（过去发生或计划），"
    "必须结合该条消息的发送时刻（行内 [MM-DD HH:MM] 前缀）与当前时间推理先后，"
    "不得当作正在发生；\n"
    "- 对用户当前所处位置/状态不确定时直接问，"
    "不要替用户假设（在宿舍/在操场/在教室这类）；\n"
    "- 不要虚构自己所处的环境、天气或状态当事实；行首 [MM-DD HH:MM] 是系统给历史"
    "消息加的时间注记（元数据），**你回复时绝对不要写出任何这类前缀**。"
)
def time_anchor_line(last_message_at: object = None, now: datetime | None = None) -> str:
    wall = _wall_clock(now)
    head = (
        f"[时间锚点] {wall:%Y-%m-%d} {_WEEKDAY_CN[wall.weekday()]} {wall:%H:%M}（北京时间）"
    )
    last = beijing_wall(last_message_at)
    if last is None:
        head += " | 本会话暂无历史消息"
    else:
        gap = (wall - last).total_seconds()
        if gap <= 0:
            head += " | 上一条消息就在刚才"
        else:
            head += f" | 上一条消息：{humanize_gap_cn(gap)}前（{last:%m-%d %H:%M}）"
    return f"{head}\n{TIME_REASONING_GUIDE}"
