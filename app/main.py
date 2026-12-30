"""FastAPI entry point. Run with: uvicorn app.main:app --reload"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import time

from app import messages, poller, sysinfo
from app.prefs import Prefs
from app.logos import LogoCache, airline_code
from app.cache import Cache
from app.config import ROOT, load_config
from app.geo import haversine_km
from app.sources.adsbdb import Enricher, route_summary, route_text
from app.sources import livefeed, weather as weather_src
from app.sources.livefeed import Plane
from app.state import SkyState
from app.views import Views
from app.wow import WowTracker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
messages.install()   # recent warnings -> "Device info" panel

config = load_config()
state = SkyState()
# WHATSUP_DB overrides the cache location (tests use ":memory:").
cache = Cache(os.environ.get("WHATSUP_DB") or ROOT / "data" / "whatsup.db")
enricher = Enricher(cache)
wow = WowTracker(config.wow_max_distance_km, config.wow_max_altitude_ft)
views = Views(config, state)
weather = weather_src.WeatherState()
# WHATSUP_DATA overrides where downloaded files live (tests use a temp dir).
DATA_DIR = Path(os.environ.get("WHATSUP_DATA") or ROOT / "data")
logos = LogoCache(DATA_DIR / "logos")
prefs = Prefs(DATA_DIR / "prefs.json")
STARTED = time.time()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # WHATSUP_NO_POLL=1 disables all network activity (used by tests).
    messages.recent.add("Server started")
    tasks = []
    if os.environ.get("WHATSUP_NO_POLL") != "1":
        tasks.append(asyncio.create_task(poller.run(config, state, enricher, wow, views)))
        tasks.append(asyncio.create_task(enricher.run()))
        tasks.append(asyncio.create_task(weather_src.run(config, weather)))
    yield
    for task in tasks:
        task.cancel()
    for task in tasks:
        with contextlib.suppress(asyncio.CancelledError):
            await task


STATIC_DIR = ROOT / "static"

app = FastAPI(title="WhatsUp", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


# Handlers are `async def` so they run on the event-loop thread, same as the cache writer.

@app.get("/api/planes")
async def api_planes(view: str = "home", lat: float | None = None, lon: float | None = None,
                     r: float | None = None) -> dict:
    """Planes for one map view. The "Plane overhead" (wow) info is always about home.

    view=area&lat=..&lon=..&r=..: "Search this area" (wherever the map was dragged to).
    """
    area = None
    if view == "area":
        if lat is None or lon is None or r is None:
            raise HTTPException(400, "view=area needs lat, lon and r")
        try:
            area = views.area(lat, lon, r)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
    v, st = views.request(view, view=area)
    snap = st.snapshot()
    for p in snap["planes"]:
        status, route = enricher.route(p["callsign"])
        p["route"] = route_summary(route)
        p["route_status"] = status
        p["wow"] = p["hex"] in wow.active
    snap["wow"] = wow_info()
    return {"home": {"lat": config.home_lat, "lon": config.home_lon}, "view": v.id, **snap}


def find_live(hex_: str) -> Plane | None:
    for st in views.all_states():
        for p in st.planes:
            if p.hex == hex_:
                return p
    return None


def wow_info() -> dict | None:
    """The WOW plane to show right now (nearest active), or None."""
    cur = wow.current(state.planes)
    if cur is None:
        return None
    p, wp = cur
    route_status, route = enricher.route(p.callsign, priority=True)
    _, aircraft = enricher.aircraft(p.hex)
    return {
        "hex": p.hex,
        "event": f"{p.hex}-{int(wp.started)}",   # changes once per pass: frontend flashes once
        "callsign": p.callsign,
        "airline": (route or {}).get("airline") or (aircraft or {}).get("owner"),
        "type": " ".join(filter(None, [(aircraft or {}).get("manufacturer"),
                                       (aircraft or {}).get("type")])) or p.type,
        "alt_ft": p.alt_ft,
        "gs_kt": p.gs_kt,
        "vrate_fpm": p.vrate_fpm,
        "dist_km": p.dist_km,
        "route": route_summary(route),
        "route_status": route_status,
    }


@app.get("/api/plane/{hex_}")
async def api_plane(hex_: str) -> dict:
    """Everything we know about one plane, for the tap card. Lookups jump the queue."""
    hex_ = hex_.strip().lower()
    live = find_live(hex_)
    callsign = live.callsign if live else None
    route_status, route = enricher.route(callsign, priority=True)
    aircraft_status, aircraft = enricher.aircraft(hex_, priority=True)
    if live is None and aircraft is None:
        raise HTTPException(404, "plane not in range")
    code = airline_code(route, aircraft, callsign)
    return {
        "airline_icao": code,
        "logo_url": f"/api/logo/{code}" if code else None,
        "hex": hex_,
        "callsign": callsign,
        "live": live.to_dict() if live else None,
        "route_status": route_status,        # found | unknown | pending
        "route": route,
        "route_text": "Looking up…" if route_status == "pending" else route_text(route),
        "airline": (route or {}).get("airline") or (aircraft or {}).get("owner"),
        "aircraft_status": aircraft_status,
        "aircraft": aircraft,
    }


@app.post("/api/debug/simulate-wow")
async def simulate_wow(callsign: str = "BAW801", seconds: float = 45) -> dict:
    """Put a fake low plane right next to home so the WOW alert can be tested any time.
    Triggered by opening the page with ?simulate=wow (optionally &callsign=XYZ123)."""
    seconds = max(5.0, min(seconds, 300.0))
    lat, lon = config.home_lat + 0.007, config.home_lon + 0.004   # ~0.9 km NE
    fake = Plane(
        hex="sim001", callsign=callsign.strip().upper()[:8] or None, registration="SIM-WOW",
        type="A20N", lat=lat, lon=lon, track=250.0, alt_ft=2500, on_ground=False,
        gs_kt=160.0, vrate_fpm=-700, squawk=None, category="A3",
        dist_km=round(haversine_km(config.home_lat, config.home_lon, lat, lon), 2),
    )
    wow.active.pop(fake.hex, None)       # allow re-triggering straight away
    wow.last_fired.pop(fake.hex, None)
    state.simulate(fake, seconds)
    poller.check_wow(state, wow, enricher)
    return {"ok": True, "hex": fake.hex, "callsign": fake.callsign, "seconds": seconds}


# Allowed by deploy/sudoers-whatsup (and nothing else is).
POWER_CMDS = {
    "shutdown": ["sudo", "-n", "/usr/bin/systemctl", "poweroff"],
    "reboot": ["sudo", "-n", "/usr/bin/systemctl", "reboot"],
}
LOCAL_CLIENTS = {"127.0.0.1", "::1"}


@app.post("/api/system/{action}")
async def system_power(action: str, request: Request) -> dict:
    """Turn off or restart the Pi (the buttons in the ⏻ dialog). Only when enabled by the Pi's
    service, and only for the Pi's own browser: other devices on the network get 403."""
    cmd = POWER_CMDS.get(action)
    if cmd is None:
        raise HTTPException(404, "unknown action")
    if not config.allow_shutdown:
        raise HTTPException(403, "power control is not enabled on this machine")
    client = request.client.host if request.client else ""
    if client not in LOCAL_CLIENTS:
        raise HTTPException(403, "only allowed from the display itself")

    async def later():
        await asyncio.sleep(1.5)   # let the response (and the goodbye screen) through first
        logging.getLogger("whatsup").warning("%s requested from the screen", action)
        proc = await asyncio.create_subprocess_exec(*cmd)
        await proc.wait()

    app.state.power_task = asyncio.create_task(later())
    return {"ok": True, "action": action}


@app.get("/api/logo/{code}")
async def airline_logo(code: str) -> FileResponse:
    """Airline logo PNG by ICAO code, downloaded once and then served from data/logos/."""
    path = await logos.get(code)
    if path is None:
        raise HTTPException(404, "no logo")
    return FileResponse(path, media_type="image/png",
                        headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/system/info")
async def system_info() -> dict:
    """The "Device info" panel: SSH address, network, health, data feeds, recent messages."""
    info = await sysinfo.collect()
    info["planes"] = len(state.planes)
    info["feed_updated"] = state.updated
    info["feed_error"] = state.last_error
    info["provider"] = livefeed.PROVIDERS[config.provider]["name"]
    info["weather_updated"] = weather.updated
    info["weather_error"] = weather.error
    info["lookups_queued"] = enricher.queue_length
    info["server_started"] = STARTED
    info["messages"] = messages.recent.recent(8)
    return info


@app.get("/api/prefs")
async def get_prefs() -> dict:
    return prefs.values


@app.post("/api/prefs")
async def set_prefs(changes: dict) -> dict:
    """Screen settings (theme), saved on the server so they survive a restart."""
    try:
        return prefs.update(changes)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@app.get("/api/weather")
async def api_weather() -> dict:
    """Current conditions + today and the next 3 days (Open-Meteo, refreshed by the server)."""
    return {"place": config.weather_name, **weather.snapshot()}


@app.get("/api/status")
async def api_status() -> dict:
    return {
        "updated": state.updated,
        "planes": len(state.planes),
        "last_error": state.last_error,
        "lookup_queue": enricher.queue_length,
        "lookups_made": enricher.requests_made,
        "cached_routes": cache.count("route"),
        "cached_aircraft": cache.count("aircraft"),
        "wow_active": list(wow.active),
        "views_polled": ["home", *(v.id for v, _ in views.active())],
    }


@app.get("/api/config")
def api_config() -> dict:
    return {
        "home": {"lat": config.home_lat, "lon": config.home_lon, "name": config.home_name},
        "radius_km": config.radius_km,
        "poll_seconds": config.poll_seconds,
        "wow": {
            "max_distance_km": config.wow_max_distance_km,
            "max_altitude_ft": config.wow_max_altitude_ft,
        },
        "units": config.units,
        "zoom": config.zoom,
        "zoom_offset": config.zoom_offset,
        "tile_url": config.tile_url,
        "tile_labels_url": config.tile_labels_url,
        "tile_max_zoom": config.tile_max_zoom,
        "tile_attribution": config.tile_attribution,
        "data_attribution": livefeed.PROVIDERS[config.provider]["credit"],
        "views": [
            {"id": v.id, "name": v.name, "label": v.label, "lat": v.lat, "lon": v.lon,
             "radius_km": v.radius_km}
            for v in config.views
        ],
        "view_idle_return_s": config.view_idle_return_s,
        "can_shutdown": config.allow_shutdown,
        "weather_name": config.weather_name,
        "tile_url_light": config.tile_url_light,
        "tile_labels_url_light": config.tile_labels_url_light,
        "prefs": prefs.values,
    }
