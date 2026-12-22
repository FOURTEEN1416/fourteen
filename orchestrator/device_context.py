"""设备上下文自然语言块（电量 / 位置 / 使用情况 / 屏幕网络时间）。

只读取 app_v1 设备库，不写长期记忆、不写世界账本；精确坐标不进入提示，
位置只呈现城市与粗化信息。同意开关为 false 的分区不出现在块里。
"""

from __future__ import annotations

import datetime
import logging

from api.app_v1 import store_device

logger = logging.getLogger("orchestrator.device_context")


def device_context_block(user_id: int, character_id: str = "") -> str:
    """组装设备状态提示块；无可用上下文时返回空串（不阻断主链）。"""
    try:
        ctx = store_device.latest_context(int(user_id))
        if ctx is None:
            return ""
        prefs = store_device.get_prefs(int(user_id), str(ctx.get("device_id") or ""))
    except Exception as exc:  # noqa: BLE001
        logger.debug("设备上下文读取失败（忽略）: %s", exc)
        return ""

    lines: list[str] = ["# 她此刻能参照的设备状态"]

    battery = ctx.get("battery")
    if isinstance(battery, dict) and prefs.get("battery", True):
        level = battery.get("level")
        charging = battery.get("charging")
        if level is not None:
            seg = f"电量 {int(level)}%"
            if charging:
                seg += "，正在充电"
            elif int(level) <= 20:
                seg += "，电量偏低，可以自然提醒她留意充电"
            lines.append(f"- {seg}")

    location = ctx.get("location")
    if isinstance(location, dict) and prefs.get("location", True):
        city = str(location.get("city") or "").strip()
        if city:
            lines.append(f"- 所在城市：{city}")

    usage = ctx.get("usage")
    if isinstance(usage, dict) and prefs.get("usage", True):
        apps = usage.get("top_apps") or []
        parts = [
            f"{a.get('label') or a.get('package')}（{a.get('minutes')} 分钟）"
            for a in apps[:3]
            if isinstance(a, dict)
        ]
        seg = "最近用过：" + "、".join(parts) if parts else "最近没有明显应用使用"
        total = usage.get("total_minutes")
        if isinstance(total, (int, float)):
            seg += f"，合计约 {int(total)} 分钟"
        lines.append(f"- {seg}")

    extra: list[str] = []
    screen_on = ctx.get("screen_on")
    if screen_on is not None:
        extra.append("屏幕亮着" if screen_on else "屏幕熄灭")
    network = str(ctx.get("network") or "").strip()
    if network:
        extra.append(f"网络 {network}")
    if extra:
        lines.append("- " + "，".join(extra))

    now = datetime.datetime.now().strftime("%H:%M")
    lines.append(f"- 当前时间 {now}")
    lines.append(
        "注意：不要说出精确坐标，不要表现出一直在监视用户；这些只是聊天时的自然参照，"
        "也不要把设备细节写进长期记忆。"
    )
    return "\n".join(lines)
