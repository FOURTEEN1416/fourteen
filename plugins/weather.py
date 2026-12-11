from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger("weather_plugin")
try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False
WEATHER_TRIGGERS = {
    "rain": ["雨", "雷阵雨", "小雨", "中雨", "大雨", "暴雨"],
    "snow": ["雪", "小雪", "中雪", "大雪"],
    "hot": ["晴"],
    "cold": ["多云", "阴"],
}
class WeatherPlugin:
    def __init__(
        self,
        api_key: str = "",
        city: str = "Shanghai",
        *,
        allow_simulation: bool = False,
        cache_ttl_minutes: int = 30,
    ):
        self.api_key = api_key or os.environ.get("OPENWEATHERMAP_API_KEY", "")
        self.city = city
        self.allow_simulation = allow_simulation
        self._cache: dict[str, tuple[datetime, dict[str, Any]]] = {}
        self._cache_lock = threading.Lock()
        self._cache_ttl = timedelta(minutes=cache_ttl_minutes)
    def get_weather(self, city: str = "") -> dict[str, Any] | None:
        target = str(city or self.city)
        if not target:
            return None
        now = datetime.now(tz=timezone.utc)
        with self._cache_lock:
            hit = self._cache.get(target)
            if hit and now - hit[0] < self._cache_ttl:
                return dict(hit[1])
        if self.api_key and HAS_HTTPX:
            data = self._fetch_from_api(target)
            if data is not None:
                return data
            if self.allow_simulation:
                return self._simulate(target)
            return None
        if self.allow_simulation:
            return self._simulate(target)
        return None
    def check_trigger(self) -> dict[str, Any] | None:
        weather = self.get_weather()
        if not weather:
            return None
        condition = weather.get("condition", "")
        temp = weather.get("temp", 20)
        if condition in ["rain", "thunderstorm", "drizzle"]:
            return {
                "type": "weather_rain",
                "message": "今天下雨了，带伞了吗？别淋湿了",
            }
        if condition in ["snow"]:
            return {
                "type": "weather_snow",
                "message": "下雪了！注意保暖，别着凉了",
            }
        if temp > 35:
            return {
                "type": "weather_hot",
                "message": f"今天{temp}°C，好热...记得多喝水",
            }
        if temp < 5:
            return {
                "type": "weather_cold",
                "message": f"今天才{temp}°C，多穿点！",
            }
        return None
    def get_description(self) -> str:
        weather = self.get_weather()
        if not weather:
            return "天气数据获取失败"
        desc = weather.get("description", "")
        temp = weather.get("temp", 0)
        return f"{self.city} {desc} {temp}°C"
    def _fetch_from_api(self, city: str) -> dict[str, Any] | None:
        url = "https://api.openweathermap.org/data/2.5/weather"
        params = {"q": city, "appid": self.api_key, "units": "metric", "lang": "zh_cn"}
        try:
            with httpx.Client(timeout=10) as client:
                resp = client.get(url, params=params)
                resp.raise_for_status()
                data = resp.json()
                result = {
                    "city": city,
                    "condition": data["weather"][0]["main"].lower(),
                    "description": data["weather"][0]["description"],
                    "temp": data["main"]["temp"],
                    "humidity": data["main"]["humidity"],
                    "wind": data["wind"]["speed"],
                    "icon": data["weather"][0]["icon"],
                    "source": "openweathermap",
                }
                with self._cache_lock:
                    self._cache[city] = (datetime.now(tz=timezone.utc), result)
                return result
        except Exception as e:  # noqa: BLE001
            logger.warning("Weather API failed for %s: %s", city, e)
            return None
    def _simulate(self, city: str) -> dict[str, Any]:
        import random
        conditions = ["clear", "clouds", "rain", "clear", "clouds"]
        descriptions = ["晴", "多云", "小雨", "晴", "多云"]
        idx = random.randint(0, len(conditions) - 1)
        return {
            "city": city,
            "condition": conditions[idx],
            "description": descriptions[idx],
            "temp": random.randint(15, 32),
            "humidity": random.randint(40, 80),
            "wind": random.randint(0, 15),
            "icon": "01d",
            "source": "simulation",
        }
    def health_check(self) -> dict:
        return {
            "api_configured": bool(self.api_key),
            "httpx_available": HAS_HTTPX,
            "simulation_enabled": self.allow_simulation,
            "city": self.city,
            "cached_cities": sorted(self._cache.keys()),
        }
