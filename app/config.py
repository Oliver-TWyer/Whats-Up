"""Load config.toml (settings) and .env (secrets) into a frozen dataclass."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class View:
    """A place the map can be centred on (button in the corner). "home" is always first."""
    id: str
    name: str
    label: str        # short text on the button, e.g. "LHR"
    lat: float
    lon: float
    radius_km: float


@dataclass(frozen=True)
class Config:
    home_lat: float
    home_lon: float
    home_name: str
    radius_km: float
    poll_seconds: float
    show_ground: bool
    provider: str                # live aircraft source: "adsbfi" or "adsblol"
    wow_max_distance_km: float
    wow_max_altitude_ft: float
    units: str
    zoom: int
    zoom_offset: int            # extra zoom steps past "fit the ring"
    tile_url: str
    tile_labels_url: str
    tile_max_zoom: int
    tile_attribution: str
    tile_url_light: str         # light mode ("" = use tile_url in both)
    tile_labels_url_light: str
    host: str
    port: int
    views: tuple[View, ...]
    view_idle_return_s: float   # go back to Home after this long without a touch (0 = never)
    allow_shutdown: bool        # on-screen power button; only the Pi's service turns this on
    weather_name: str
    weather_lat: float
    weather_lon: float
    weather_refresh_s: float
    anthropic_api_key: str | None  # unused in v1; for later AI commentary


def load_config(path: Path | None = None) -> Config:
    load_dotenv(ROOT / ".env")
    if path is None and os.environ.get("WHATSUP_CONFIG"):
        path = Path(os.environ["WHATSUP_CONFIG"])
    if path is None:
        # config.toml is your own (gitignored); without one, run on the example's placeholders.
        path = ROOT / "config.toml"
        if not path.exists():
            path = ROOT / "config.example.toml"
    with open(path, "rb") as f:
        raw = tomllib.load(f)

    home, radar, wow = raw["home"], raw["radar"], raw["wow"]
    display, server = raw.get("display", {}), raw.get("server", {})
    weather = raw.get("weather", {})
    radius_km = float(radar.get("radius_km", 40))
    provider = str(radar.get("provider", "adsbfi")).lower()
    if provider not in ("adsbfi", "adsblol"):
        raise ValueError(f"config.toml: unknown provider {provider!r} (use adsbfi or adsblol)")
    views = [View("home", home.get("name", "Home"), "⌂", float(home["lat"]), float(home["lon"]),
                  radius_km)]
    for i, v in enumerate(raw.get("views", [])):
        vid = str(v.get("id") or v.get("label") or f"view{i}").lower()
        if vid == "home" or any(x.id == vid for x in views):
            raise ValueError(f"config.toml: duplicate view id {vid!r}")
        views.append(View(
            id=vid,
            name=str(v.get("name", vid)),
            label=str(v.get("label", vid.upper()))[:4],
            lat=float(v["lat"]),
            lon=float(v["lon"]),
            radius_km=float(v.get("radius_km", radius_km)),
        ))
    return Config(
        home_lat=float(home["lat"]),
        home_lon=float(home["lon"]),
        home_name=home.get("name", "Home"),
        radius_km=radius_km,
        poll_seconds=max(5.0, float(radar.get("poll_seconds", 10))),
        show_ground=bool(radar.get("show_ground", False)),
        provider=provider,
        wow_max_distance_km=float(wow.get("max_distance_km", 2.0)),
        wow_max_altitude_ft=float(wow.get("max_altitude_ft", 10000)),
        units=display.get("units", "aviation"),
        zoom=int(display.get("zoom", 0)),
        zoom_offset=int(display.get("zoom_offset", 0)),
        tile_url=display.get(
            "tile_url", "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
        ),
        tile_labels_url=display.get("tile_labels_url", ""),
        tile_url_light=display.get("tile_url_light", ""),
        tile_labels_url_light=display.get("tile_labels_url_light", ""),
        tile_max_zoom=int(display.get("tile_max_zoom", 18)),
        tile_attribution=display.get(
            "tile_attribution", "&copy; OpenStreetMap contributors"
        ),
        host=server.get("host", "0.0.0.0"),
        port=int(server.get("port", 8000)),
        views=tuple(views),
        view_idle_return_s=float(display.get("view_idle_return_s", 300)),
        # Deliberately NOT in config.toml: set by deploy/whatsup.service on the Pi, so the
        # dev PC can never be powered off by the button.
        allow_shutdown=os.environ.get("WHATSUP_ALLOW_SHUTDOWN") == "1",
        weather_name=str(weather.get("name", home.get("name", "Home"))),
        weather_lat=float(weather.get("lat", home["lat"])),
        weather_lon=float(weather.get("lon", home["lon"])),
        weather_refresh_s=60 * max(10.0, float(weather.get("refresh_minutes", 15))),
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY") or None,
    )
