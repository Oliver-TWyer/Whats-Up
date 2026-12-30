"""Live aircraft near a point, from a community ADS-B network.

Providers (choose with `provider` in config.toml [radar]); both return readsb-style
{"ac": [...]} JSON, radius in nautical miles (max 250):
  adsbfi  - https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/{nm}
            no key, 1 request/second, personal non-commercial use, must credit adsb.fi (default)
  adsblol - https://api.adsb.lol/v2/point/{lat}/{lon}/{nm}
            no key = only 500 requests/day per IP (too few for a live map); see api.adsb.lol/docs

Raw entries are readsb-style dicts. Quirks handled here:
  - `alt_baro` is an int (ft) or the string "ground"
  - `flight` (callsign) is space-padded and may be missing
  - `track` may be missing; fall back to true/mag heading
  - ground vehicles / towers have category C* or t in {GND, TWR, ...}

Run as a script to print a table of planes near home:
    python -m app.sources.livefeed
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import httpx

from app.geo import haversine_km, km_to_nm

PROVIDERS: dict[str, dict[str, str]] = {
    "adsbfi": {
        "name": "adsb.fi",
        "url": "https://opendata.adsb.fi/api/v3/lat/{lat:.4f}/lon/{lon:.4f}/dist/{nm}",
        "credit": 'Aircraft: <a href="https://adsb.fi">adsb.fi</a>',
    },
    "adsblol": {
        "name": "adsb.lol",
        "url": "https://api.adsb.lol/v2/point/{lat:.4f}/{lon:.4f}/{nm}",
        "credit": 'Aircraft: <a href="https://adsb.lol">adsb.lol</a> (ODbL)',
    },
}
DEFAULT_PROVIDER = "adsbfi"
USER_AGENT = "WhatsUp-PiDisplay/1.0"
STALE_POSITION_S = 60  # ignore positions older than this


@dataclass
class Plane:
    hex: str
    callsign: str | None
    registration: str | None
    type: str | None          # ICAO type code, e.g. "A320"
    lat: float
    lon: float
    track: float | None       # degrees, 0 = north
    alt_ft: int | None        # barometric altitude; None if unknown
    on_ground: bool
    gs_kt: float | None       # ground speed, knots
    vrate_fpm: int | None     # vertical rate, ft/min
    squawk: str | None
    category: str | None
    dist_km: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def _clean_str(v: Any) -> str | None:
    if not isinstance(v, str):
        return None
    v = v.strip()
    return v or None


NON_AIRCRAFT_TYPES = {"GND", "TWR", "SERV", "EMER"}


def is_surface_object(raw: dict[str, Any]) -> bool:
    """Ground vehicles, towers and other non-aircraft (ADS-B category C*)."""
    cat = raw.get("category") or ""
    return cat.startswith("C") or raw.get("t") in NON_AIRCRAFT_TYPES


def normalise(raw: dict[str, Any], home_lat: float, home_lon: float) -> Plane | None:
    """Turn one raw adsb.lol entry into a Plane, or None if unusable."""
    hex_ = _clean_str(raw.get("hex"))
    lat, lon = _num(raw.get("lat")), _num(raw.get("lon"))
    if not hex_ or lat is None or lon is None:
        return None
    seen_pos = _num(raw.get("seen_pos"))
    if seen_pos is not None and seen_pos > STALE_POSITION_S:
        return None
    if is_surface_object(raw):
        return None

    alt = raw.get("alt_baro")
    on_ground = alt == "ground"
    alt_ft = None if on_ground else _num(alt)
    if alt_ft is None and not on_ground:
        alt_ft = _num(raw.get("alt_geom"))

    track = _num(raw.get("track"))
    if track is None:
        track = _num(raw.get("true_heading")) or _num(raw.get("mag_heading"))

    vrate = _num(raw.get("baro_rate"))
    if vrate is None:
        vrate = _num(raw.get("geom_rate"))

    return Plane(
        hex=hex_.lower(),
        callsign=_clean_str(raw.get("flight")),
        registration=_clean_str(raw.get("r")),
        type=_clean_str(raw.get("t")),
        lat=lat,
        lon=lon,
        track=track,
        alt_ft=int(alt_ft) if alt_ft is not None else (0 if on_ground else None),
        on_ground=on_ground,
        gs_kt=_num(raw.get("gs")),
        vrate_fpm=int(vrate) if vrate is not None else None,
        squawk=_clean_str(raw.get("squawk")),
        category=_clean_str(raw.get("category")),
        dist_km=round(haversine_km(home_lat, home_lon, lat, lon), 2),
    )


def parse_response(
    data: dict[str, Any], home_lat: float, home_lon: float, radius_km: float | None = None,
    centre: tuple[float, float] | None = None,
) -> list[Plane]:
    """Normalise a whole /v2/point response.

    dist_km is always measured from home. The radius filter and the sort order use `centre`
    (the point the request was made around), which defaults to home.
    """
    clat, clon = centre or (home_lat, home_lon)
    keyed = []
    for raw in data.get("ac") or []:
        if not isinstance(raw, dict):
            continue
        p = normalise(raw, home_lat, home_lon)
        if p is None:
            continue
        d = p.dist_km if centre is None else haversine_km(clat, clon, p.lat, p.lon)
        if radius_km is not None and d > radius_km:
            continue
        keyed.append((d, p))
    keyed.sort(key=lambda dp: dp[0])
    return [p for _, p in keyed]


def point_url(lat: float, lon: float, radius_km: float, provider: str = DEFAULT_PROVIDER) -> str:
    radius_nm = min(250, max(1, math.ceil(km_to_nm(radius_km))))
    return PROVIDERS[provider]["url"].format(lat=lat, lon=lon, nm=radius_nm)


async def fetch_planes(
    client: httpx.AsyncClient, lat: float, lon: float, radius_km: float,
    home: tuple[float, float] | None = None, provider: str = DEFAULT_PROVIDER,
) -> list[Plane]:
    """Fetch planes within radius_km of (lat, lon). dist_km is measured from `home`
    (defaults to the same point). Raises httpx errors on failure."""
    resp = await client.get(point_url(lat, lon, radius_km, provider))
    resp.raise_for_status()
    hlat, hlon = home or (lat, lon)
    centre = None if home is None else (lat, lon)
    return parse_response(resp.json(), hlat, hlon, radius_km, centre)


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=10.0)


def _print_table(planes: list[Plane]) -> None:
    def fmt(v: Any, spec: str = "") -> str:
        return "-" if v is None else format(v, spec)

    print(f"{'HEX':7} {'CALLSIGN':9} {'TYPE':5} {'ALT ft':>7} {'GS kt':>6} {'TRK':>4} {'DIST km':>8}")
    for p in planes:
        alt = "ground" if p.on_ground else fmt(p.alt_ft)
        print(
            f"{p.hex:7} {fmt(p.callsign):9} {fmt(p.type):5} {alt:>7} "
            f"{fmt(p.gs_kt, '.0f'):>6} {fmt(p.track, '.0f'):>4} {p.dist_km:>8.1f}"
        )
    airborne = sum(not p.on_ground for p in planes)
    print(f"\n{len(planes)} aircraft ({airborne} airborne)")


async def _main() -> None:
    from app.config import load_config

    cfg = load_config()
    async with make_client() as client:
        planes = await fetch_planes(client, cfg.home_lat, cfg.home_lon, cfg.radius_km,
                                    provider=cfg.provider)
    print(f"[{PROVIDERS[cfg.provider]['name']}] Planes within {cfg.radius_km:g} km of {cfg.home_name} ({cfg.home_lat}, {cfg.home_lon})\n")
    _print_table(planes)


if __name__ == "__main__":
    import asyncio

    asyncio.run(_main())
