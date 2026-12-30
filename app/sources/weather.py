"""Weather forecast from Open-Meteo (free, no key, non-commercial; data CC BY 4.0).

The server fetches it every `weather_refresh_s` and keeps the latest good answer in memory;
the browser only ever asks /api/weather.

CLI: python -m app.sources.weather
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time

import httpx

log = logging.getLogger(__name__)

USER_AGENT = "WhatsUp-PiDisplay/1.0"
URL = "https://api.open-meteo.com/v1/forecast"
CREDIT = "Weather: Open-Meteo.com (CC BY 4.0)"
RETRY_S = 300          # after a failed fetch
FORECAST_DAYS = 4      # today + the next 3 days

# WMO weather interpretation codes -> (text, icon key). Icon keys match WX_ICONS in app.js.
WMO: dict[int, tuple[str, str]] = {
    0: ("Clear", "sun"),
    1: ("Mostly clear", "sun"),
    2: ("Partly cloudy", "partly"),
    3: ("Cloudy", "cloud"),
    45: ("Fog", "fog"),
    48: ("Freezing fog", "fog"),
    51: ("Light drizzle", "drizzle"),
    53: ("Drizzle", "drizzle"),
    55: ("Heavy drizzle", "drizzle"),
    56: ("Freezing drizzle", "drizzle"),
    57: ("Freezing drizzle", "drizzle"),
    61: ("Light rain", "rain"),
    63: ("Rain", "rain"),
    65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "rain"),
    67: ("Freezing rain", "rain"),
    71: ("Light snow", "snow"),
    73: ("Snow", "snow"),
    75: ("Heavy snow", "snow"),
    77: ("Snow grains", "snow"),
    80: ("Light showers", "rain"),
    81: ("Showers", "rain"),
    82: ("Heavy showers", "rain"),
    85: ("Snow showers", "snow"),
    86: ("Heavy snow showers", "snow"),
    95: ("Thunderstorm", "thunder"),
    96: ("Thunderstorm, hail", "thunder"),
    99: ("Thunderstorm, hail", "thunder"),
}
NIGHT = {"sun": "moon", "partly": "partly-night"}


def describe(code: int | None, is_day: bool = True) -> tuple[str, str]:
    """(text, icon key) for a WMO code. Unknown codes are shown as plain cloud."""
    text, icon = WMO.get(int(code) if code is not None else -1, ("Cloudy", "cloud"))
    if not is_day:
        icon = NIGHT.get(icon, icon)
    return text, icon


def _round(x: float | None) -> int | None:
    return None if x is None else round(x)


def parse_forecast(data: dict) -> dict:
    """Open-Meteo JSON -> {current: {...}, days: [{...}, ...]} with whole-number values."""
    cur = data.get("current") or {}
    text, icon = describe(cur.get("weather_code"), bool(cur.get("is_day", 1)))
    current = {
        "temp_c": _round(cur.get("temperature_2m")),
        "code": cur.get("weather_code"),
        "text": text,
        "icon": icon,
        "wind_mph": _round(cur.get("wind_speed_10m")),
    }
    daily = data.get("daily") or {}
    days = []
    for i, date in enumerate(daily.get("time", [])):
        def col(name: str):
            vals = daily.get(name) or []
            return vals[i] if i < len(vals) else None

        code = col("weather_code")
        dtext, dicon = describe(code)
        days.append({
            "date": date,
            "label": "Today" if i == 0 else dt.date.fromisoformat(date).strftime("%a"),
            "code": code,
            "text": dtext,
            "icon": dicon,
            "max_c": _round(col("temperature_2m_max")),
            "min_c": _round(col("temperature_2m_min")),
            "rain_pct": col("precipitation_probability_max"),
        })
    return {"current": current, "days": days}


def params(lat: float, lon: float) -> dict:
    return {
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "current": "temperature_2m,weather_code,is_day,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": "Europe/London",
        "forecast_days": FORECAST_DAYS,
        "wind_speed_unit": "mph",
    }


async def fetch(client: httpx.AsyncClient, lat: float, lon: float) -> dict:
    r = await client.get(URL, params=params(lat, lon))
    r.raise_for_status()
    return parse_forecast(r.json())


class WeatherState:
    """Latest good forecast. Old data is kept when a fetch fails."""

    def __init__(self) -> None:
        self.data: dict | None = None
        self.updated: float | None = None
        self.error: str | None = None

    def set(self, data: dict) -> None:
        self.data, self.updated, self.error = data, time.time(), None

    def snapshot(self) -> dict:
        return {
            "updated": self.updated,
            "ok": self.error is None and self.data is not None,
            "current": self.data["current"] if self.data else None,
            "days": self.data["days"] if self.data else None,
            "credit": CREDIT,
        }


async def run(cfg, ws: WeatherState) -> None:
    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=15.0) as client:
        while True:
            try:
                ws.set(await fetch(client, cfg.weather_lat, cfg.weather_lon))
                delay = cfg.weather_refresh_s
            except Exception as e:  # never let the weather kill anything
                ws.error = f"{type(e).__name__}: {e}"
                log.warning("Weather fetch failed: %s", ws.error)
                delay = RETRY_S
            await asyncio.sleep(delay)


if __name__ == "__main__":
    from app.config import load_config

    async def _main() -> None:
        cfg = load_config()
        async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=15.0) as c:
            w = await fetch(c, cfg.weather_lat, cfg.weather_lon)
        cur = w["current"]
        print(f"{cfg.weather_name}: {cur['temp_c']}°C {cur['text']}, wind {cur['wind_mph']} mph")
        for d in w["days"]:
            print(f"  {d['label']:<6} {d['max_c']:>3}/{d['min_c']:<3}°C  {d['rain_pct']:>3}%  {d['text']}")

    asyncio.run(_main())
