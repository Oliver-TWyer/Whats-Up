"""adsbdb client: flight routes (by callsign) and aircraft details (by ICAO hex).

API:
  GET https://api.adsbdb.com/v0/callsign/{CALLSIGN} -> {"response": {"flightroute": {...}}}
  GET https://api.adsbdb.com/v0/aircraft/{hex}      -> {"response": {"aircraft": {...}}}
  Unknown -> HTTP 404 {"response": "unknown callsign" | "unknown aircraft"}

Lookups never block the API or the map: `Enricher.route()` / `.aircraft()` return whatever is
cached right now and queue a lookup if needed. One background worker drains the queue at about
1 request/second. Results (including "unknown") are cached in SQLite, so each callsign/hex is
fetched once.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any, Literal

import httpx

from app.cache import MISSING, Cache

log = logging.getLogger("whatsup.adsbdb")

BASE_URL = "https://api.adsbdb.com/v0"
USER_AGENT = "WhatsUp-PiDisplay/1.0"
REQUEST_INTERVAL_S = 1.0     # be polite: at most ~1 request per second
ERROR_RETRY_S = 300.0        # after a network/server error, retry that key in 5 minutes
RATE_LIMIT_PAUSE_S = 60.0    # after HTTP 429, pause all lookups for a minute

Kind = Literal["route", "aircraft"]
Status = Literal["found", "unknown", "pending"]


# ---- parsing ---------------------------------------------------------------------------

def _s(v: Any) -> str | None:
    return v.strip() or None if isinstance(v, str) else None


def _airport(a: Any) -> dict[str, Any] | None:
    if not isinstance(a, dict):
        return None
    return {
        "iata": _s(a.get("iata_code")),
        "icao": _s(a.get("icao_code")),
        "name": _s(a.get("name")),
        "city": _s(a.get("municipality")),
        "country": _s(a.get("country_name")),
        "country_iso": _s(a.get("country_iso_name")),
        "lat": a.get("latitude"),
        "lon": a.get("longitude"),
    }


def parse_route(data: Any) -> dict[str, Any] | None:
    """Normalise a /callsign response. None if it has no usable route."""
    try:
        fr = data["response"]["flightroute"]
    except (KeyError, TypeError):
        return None
    if not isinstance(fr, dict):
        return None
    origin, dest = _airport(fr.get("origin")), _airport(fr.get("destination"))
    if not origin and not dest:
        return None
    airline = fr.get("airline") if isinstance(fr.get("airline"), dict) else {}
    return {
        "callsign": _s(fr.get("callsign")),
        "callsign_iata": _s(fr.get("callsign_iata")),
        "airline": _s(airline.get("name")),
        "airline_iata": _s(airline.get("iata")),
        "airline_icao": _s(airline.get("icao")),
        "origin": origin,
        "destination": dest,
    }


def parse_aircraft(data: Any) -> dict[str, Any] | None:
    """Normalise an /aircraft response. None if missing."""
    try:
        ac = data["response"]["aircraft"]
    except (KeyError, TypeError):
        return None
    if not isinstance(ac, dict):
        return None
    return {
        "type": _s(ac.get("type")),
        "icao_type": _s(ac.get("icao_type")),
        "manufacturer": _s(ac.get("manufacturer")),
        "registration": _s(ac.get("registration")),
        "owner": _s(ac.get("registered_owner")),
        "owner_country": _s(ac.get("registered_owner_country_name")),
        "operator_icao": _s(ac.get("registered_owner_operator_flag_code")),
        "photo": _s(ac.get("url_photo")),
        "photo_thumb": _s(ac.get("url_photo_thumbnail")),
    }


def route_summary(route: dict[str, Any] | None) -> dict[str, Any] | None:
    """Small version of a route for /api/planes (sent every poll, so keep it short)."""
    if not route:
        return None

    def code(a: dict[str, Any] | None) -> str | None:
        return (a.get("iata") or a.get("icao")) if a else None

    def city(a: dict[str, Any] | None) -> str | None:
        return (a.get("city") or a.get("name")) if a else None

    o, d = route.get("origin"), route.get("destination")
    return {
        "from": code(o), "from_city": city(o),
        "to": code(d), "to_city": city(d),
        "airline": route.get("airline"),
    }


def route_text(route: dict[str, Any] | None) -> str:
    s = route_summary(route)
    if not s or not (s["from"] or s["to"]):
        return "Route unknown"
    return f"{s['from'] or '?'} → {s['to'] or '?'}"


def _norm_callsign(callsign: str | None) -> str | None:
    if not callsign:
        return None
    cs = "".join(callsign.split()).upper()
    return cs if cs.isalnum() and len(cs) <= 8 else None


def _norm_hex(hex_: str | None) -> str | None:
    if not hex_:
        return None
    h = hex_.strip().lower().lstrip("~")  # '~' marks non-ICAO (TIS-B) addresses: not in adsbdb
    if hex_.strip().startswith("~") or len(h) != 6:
        return None
    try:
        int(h, 16)
    except ValueError:
        return None
    return h


# ---- enricher ------------------------------------------------------------------------

class Enricher:
    def __init__(self, cache: Cache, client: httpx.AsyncClient | None = None,
                 interval_s: float = REQUEST_INTERVAL_S):
        self.cache = cache
        self.client = client
        self.interval_s = interval_s
        self._queue: deque[tuple[Kind, str]] = deque()
        self._queued: set[tuple[Kind, str]] = set()
        self._retry_after: dict[tuple[Kind, str], float] = {}
        self._wakeup = asyncio.Event()
        self.requests_made = 0

    # -- public, non-blocking ---------------------------------------------------------

    def route(self, callsign: str | None, priority: bool = False) -> tuple[Status, dict | None]:
        cs = _norm_callsign(callsign)
        if cs is None:
            return "unknown", None
        return self._get("route", cs, priority)

    def aircraft(self, hex_: str | None, priority: bool = False) -> tuple[Status, dict | None]:
        h = _norm_hex(hex_)
        if h is None:
            return "unknown", None
        return self._get("aircraft", h, priority)

    def want(self, callsign: str | None, hex_: str | None) -> None:
        """Queue lookups for a plane we've just seen (no-op if cached)."""
        self.route(callsign)
        self.aircraft(hex_)

    @property
    def queue_length(self) -> int:
        return len(self._queue)

    # -- internals --------------------------------------------------------------------

    def _get(self, kind: Kind, key: str, priority: bool) -> tuple[Status, dict | None]:
        cached = self.cache.get(kind, key)
        if cached is not MISSING:
            return ("found", cached) if cached is not None else ("unknown", None)
        self._enqueue(kind, key, priority)
        return "pending", None

    def _enqueue(self, kind: Kind, key: str, priority: bool) -> None:
        item = (kind, key)
        if self._retry_after.get(item, 0) > time.monotonic():
            return
        if item in self._queued:
            if priority:  # tapped: jump the queue
                self._queue.remove(item)
                self._queue.appendleft(item)
            return
        self._queued.add(item)
        (self._queue.appendleft if priority else self._queue.append)(item)
        self._wakeup.set()

    async def fetch(self, kind: Kind, key: str) -> None:
        """Do one lookup now and cache the result. Raises nothing."""
        path = f"/callsign/{key}" if kind == "route" else f"/aircraft/{key}"
        try:
            resp = await self.client.get(BASE_URL + path)
            self.requests_made += 1
            if resp.status_code == 404:
                self.cache.put(kind, key, None)
                log.info("adsbdb %s %s -> unknown", kind, key)
                return
            if resp.status_code == 429:
                log.warning("adsbdb rate limited; pausing %ds", RATE_LIMIT_PAUSE_S)
                self._retry_after[(kind, key)] = time.monotonic() + RATE_LIMIT_PAUSE_S
                await asyncio.sleep(RATE_LIMIT_PAUSE_S)
                return
            resp.raise_for_status()
            body = resp.json()
        except (httpx.HTTPError, ValueError) as e:
            log.warning("adsbdb %s %s failed: %s", kind, key, e or type(e).__name__)
            self._retry_after[(kind, key)] = time.monotonic() + ERROR_RETRY_S
            return
        data = parse_route(body) if kind == "route" else parse_aircraft(body)
        self.cache.put(kind, key, data)
        log.info("adsbdb %s %s -> %s", kind, key,
                 route_text(data) if kind == "route" else (data or {}).get("type") or "unknown")

    async def run(self) -> None:
        """Background worker: drain the queue, one request per interval."""
        own_client = self.client is None
        if own_client:
            self.client = httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=10.0)
        try:
            while True:
                if not self._queue:
                    self._wakeup.clear()
                    await self._wakeup.wait()
                    continue
                item = self._queue.popleft()
                self._queued.discard(item)
                if self.cache.get(*item) is MISSING:  # may have been filled meanwhile
                    try:
                        await self.fetch(*item)
                    except Exception:
                        log.exception("unexpected adsbdb error for %s", item)
                    await asyncio.sleep(self.interval_s)
        finally:
            if own_client:
                await self.client.aclose()
