from __future__ import annotations

import logging
from typing import Any

from tools import tool_state
from tools.base_tool import BaseTool, ToolResult

logger = logging.getLogger("weather_tool")
try:
    from plugins.weather import WeatherPlugin

    HAS_WEATHER = True
except ImportError:
    HAS_WEATHER = False


def _to_int(value: Any) -> int | None:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


class WeatherTool(BaseTool):
    name = "weather"
    description = (
        "查询城市当前天气与未来三天天气预报（含日期、最高/最低温、天气状况、"
        "降水概率）。用户问今天/明天/未来天气、适不适合出门时调用；"
        "城市按用户原话传入（如昆明）。"
    )
    permission_level = "public"
    parameters_schema = {
        "type": "object",
        "properties": {
            "city": {
                "type": "string",
                "description": "城市名称，例如昆明、北京；默认 Shanghai",
            },
            "when": {
                "type": "string",
                "enum": ["now", "today", "tomorrow", "week"],
                "description": "关心的时间范围，默认 now",
            },
        },
        "required": [],
    }

    def __init__(self, api_key: str = "", city: str = "Shanghai"):
        self._plugin = WeatherPlugin(api_key=api_key, city=city) if HAS_WEATHER else None

    def health_check(self) -> dict[str, Any]:
        if not HAS_WEATHER or self._plugin is None:
            return {
                "available": True,
                "error": "",
                "note": "插件不可用，仅 wttr.in 公开接口降级",
                "api_configured": False,
                "plugin_enabled": tool_state.is_plugin_enabled("weather"),
                "simulation_enabled": False,
                "fallback": "wttr.in",
            }
        plugin_enabled = tool_state.is_plugin_enabled("weather")
        note = ""
        if not plugin_enabled:
            note = "天气插件已停用，走 wttr.in 公开接口"
        elif not self._plugin.api_key:
            note = "未配置 OPENWEATHERMAP_API_KEY，走 wttr.in 公开接口"
        return {
            "available": True,
            "error": "",
            "note": note,
            "api_configured": bool(self._plugin.api_key),
            "plugin_enabled": plugin_enabled,
            "simulation_enabled": self._plugin.allow_simulation,
            "fallback": "wttr.in",
        }

    def execute(self, city: str = "", when: str = "now", **kwargs) -> ToolResult:
        target_city = str(city or "Shanghai").strip() or "Shanghai"
        current: dict[str, Any] | None = None
        if self._plugin and tool_state.is_plugin_enabled("weather"):
            try:
                current = self._plugin.get_weather(target_city)
            except Exception:  # noqa: BLE001
                logger.exception("插件获取天气失败，尝试降级")
                current = None
        wttr = self._fetch_wttr(target_city)
        if wttr.success and isinstance(wttr.data, dict):
            data = dict(wttr.data)
            if current and str(current.get("source") or "") != "simulation":
                # 保留插件当前天气字段（如风速/描述），并补齐预报。
                for key in ("condition", "description", "wind"):
                    if key in current:
                        data[key] = current[key]
            data["requested_when"] = str(when or "now")
            return ToolResult(True, data=data)
        if current is not None:
            data = dict(current)
            data["requested_when"] = str(when or "now")
            return ToolResult(True, data=data)
        return wttr

    def _fetch_wttr(self, city: str) -> ToolResult:
        try:
            import requests

            url = f"https://wttr.in/{city}"
            resp = requests.get(url, params={"format": "j1"}, timeout=12)
            resp.raise_for_status()
            data = resp.json()
            current = (data.get("current_condition") or [{}])[0]
            desc = ((current.get("weatherDesc") or [{}])[0] or {}).get("value", "")
            forecast: list[dict[str, Any]] = []
            for day in (data.get("weather") or [])[:3]:
                hourly = day.get("hourly") or []
                rain = None
                midday = None
                for slot in hourly:
                    try:
                        value = int(slot.get("chanceofrain") or 0)
                        rain = value if rain is None else max(rain, value)
                    except (TypeError, ValueError):
                        pass
                    if str(slot.get("time") or "").endswith("1200") or midday is None:
                        midday = slot
                day_desc = ""
                if midday:
                    day_desc = (
                        ((midday.get("weatherDesc") or [{}])[0] or {}).get("value", "")
                    )
                forecast.append(
                    {
                        "date": str(day.get("date") or ""),
                        "max_temp": _to_int(day.get("maxtempC")),
                        "min_temp": _to_int(day.get("mintempC")),
                        "avg_temp": _to_int(day.get("avgtempC")),
                        "condition": day_desc or desc,
                        "chance_of_rain": rain,
                    }
                )
            result: dict[str, Any] = {
                "city": city,
                "temperature": current.get("temp_C"),
                "condition": desc,
                "humidity": current.get("humidity"),
                "source": "wttr.in",
                "forecast": forecast,
            }
            return ToolResult(True, data=result)
        except Exception as e:  # noqa: BLE001
            logger.exception("wttr.in 降级获取天气失败")
            return ToolResult(False, error=f"天气服务暂不可用: {e}")
