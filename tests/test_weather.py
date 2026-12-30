import json
from pathlib import Path

from fastapi.testclient import TestClient

from app import main
from app.sources.weather import WeatherState, describe, parse_forecast

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "openmeteo.json").read_text())


def test_parse_forecast_current():
    w = parse_forecast(FIXTURE)
    cur = w["current"]
    assert cur["temp_c"] == 8          # 7.7 rounded
    assert cur["code"] == 61
    assert cur["text"] == "Light rain"
    assert cur["icon"] == "rain"
    assert cur["wind_mph"] == 11


def test_parse_forecast_days():
    days = parse_forecast(FIXTURE)["days"]
    assert [d["label"] for d in days] == ["Today", "Tue", "Wed", "Thu"]
    assert days[0] == {"date": "2026-12-21", "label": "Today", "code": 61, "text": "Light rain",
                       "icon": "rain", "max_c": 9, "min_c": 7, "rain_pct": 100}
    assert days[1]["icon"] == "cloud"
    assert days[2]["icon"] == "drizzle"


def test_describe_unknown_and_night():
    assert describe(1234) == ("Cloudy", "cloud")
    assert describe(None) == ("Cloudy", "cloud")
    assert describe(0, is_day=False) == ("Clear", "moon")
    assert describe(2, is_day=False)[1] == "partly-night"
    assert describe(61, is_day=False)[1] == "rain"


def test_parse_forecast_handles_missing_bits():
    w = parse_forecast({"current": {"temperature_2m": 1.4}, "daily": {"time": ["2026-12-22"]}})
    assert w["current"]["temp_c"] == 1
    assert w["days"][0]["max_c"] is None and w["days"][0]["rain_pct"] is None


def test_api_weather_before_and_after(monkeypatch):
    client = TestClient(main.app)
    ws = WeatherState()
    monkeypatch.setattr(main, "weather", ws)
    body = client.get("/api/weather").json()
    assert body["place"] == main.config.weather_name
    assert body["current"] is None and body["days"] is None and body["ok"] is False
    assert "Open-Meteo" in body["credit"]

    ws.set(parse_forecast(FIXTURE))
    body = client.get("/api/weather").json()
    assert body["ok"] is True
    assert body["current"]["temp_c"] == 8
    assert len(body["days"]) == 4
