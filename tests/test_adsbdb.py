import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.cache import DAY, MISSING, NOT_FOUND_TTL, Cache
from app.sources.adsbdb import (
    Enricher, parse_aircraft, parse_route, route_summary, route_text,
)
from app.sources.livefeed import Plane

FX = Path(__file__).parent / "fixtures"
ROUTE_OK = json.loads((FX / "adsbdb_callsign_BAW801.json").read_text())
ROUTE_UNKNOWN = json.loads((FX / "adsbdb_callsign_unknown.json").read_text())
AC_OK = json.loads((FX / "adsbdb_aircraft_400879.json").read_text())
AC_UNKNOWN = json.loads((FX / "adsbdb_aircraft_unknown.json").read_text())


# ---- parsing ----------------------------------------------------------------------

def test_parse_route():
    r = parse_route(ROUTE_OK)
    assert r["airline"] == "British Airways"
    assert r["origin"]["iata"] == "KEF" and r["origin"]["city"] == "Reykjavík"
    assert r["destination"]["iata"] == "LHR"
    assert route_text(r) == "KEF → LHR"
    s = route_summary(r)
    assert s == {"from": "KEF", "from_city": "Reykjavík", "to": "LHR",
                 "to_city": "London", "airline": "British Airways"}


@pytest.mark.parametrize("body", [ROUTE_UNKNOWN, {}, None, {"response": {"flightroute": None}},
                                  {"response": {"flightroute": {"callsign": "X"}}}])
def test_parse_route_garbage(body):
    assert parse_route(body) is None


def test_route_text_unknown():
    assert route_text(None) == "Route unknown"


def test_parse_aircraft():
    a = parse_aircraft(AC_OK)
    assert a["icao_type"] == "A319" and a["manufacturer"] == "Airbus"
    assert a["registration"] == "G-EUPJ" and a["owner"] == "British Airways"
    assert a["photo"].startswith("https://")


def test_parse_aircraft_garbage():
    assert parse_aircraft(AC_UNKNOWN) is None
    assert parse_aircraft({"response": "x"}) is None


# ---- cache ------------------------------------------------------------------------

def test_cache_found_notfound_and_expiry():
    c = Cache(":memory:")
    assert c.get("route", "BAW1") is MISSING
    c.put("route", "BAW1", {"a": 1}, now=1000)
    assert c.get("route", "BAW1", now=1001) == {"a": 1}
    c.put("route", "NOPE", None, now=1000)
    assert c.get("route", "NOPE", now=1001) is None
    assert c.get("route", "NOPE", now=1000 + NOT_FOUND_TTL + 1) is MISSING
    assert c.get("route", "BAW1", now=1000 + 31 * DAY) is MISSING


def test_cache_persists_across_restart(tmp_path):
    db = tmp_path / "x.db"
    Cache(db).put("aircraft", "400879", {"type": "A319"})
    assert Cache(db).get("aircraft", "400879") == {"type": "A319"}


# ---- enricher ---------------------------------------------------------------------

def make_enricher(responses: dict[str, httpx.Response]):
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        return responses.get(req.url.path, httpx.Response(404, json=ROUTE_UNKNOWN))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Enricher(Cache(":memory:"), client, interval_s=0), calls


async def drain(e: Enricher):
    task = asyncio.create_task(e.run())
    for _ in range(50):
        await asyncio.sleep(0)
        if not e.queue_length:
            break
    await asyncio.sleep(0.01)
    task.cancel()


def test_enricher_lookup_once_then_cached():
    async def go():
        e, calls = make_enricher({"/v0/callsign/BAW801": httpx.Response(200, json=ROUTE_OK)})
        assert e.route("BAW801") == ("pending", None)
        assert e.route("BAW801 ") == ("pending", None)  # deduped
        await drain(e)
        status, route = e.route("BAW801")
        assert status == "found" and route["destination"]["iata"] == "LHR"
        e.route("BAW801")
        await drain(e)
        assert calls == ["/v0/callsign/BAW801"]  # exactly one request
    asyncio.run(go())


def test_enricher_unknown_is_cached():
    async def go():
        e, calls = make_enricher({})
        e.route("ZZZ9999")
        await drain(e)
        assert e.route("ZZZ9999") == ("unknown", None)
        await drain(e)
        assert len(calls) == 1
    asyncio.run(go())


def test_enricher_error_not_cached_and_backs_off():
    async def go():
        e, calls = make_enricher({"/v0/callsign/BAW801": httpx.Response(503)})
        e.route("BAW801")
        await drain(e)
        assert e.route("BAW801") == ("pending", None)  # still unknown to us...
        await drain(e)
        assert len(calls) == 1                           # ...but not retried immediately
    asyncio.run(go())


def test_enricher_priority_jumps_queue():
    async def go():
        e, _ = make_enricher({})
        e.route("AAA1")
        e.route("BBB2")
        e.aircraft("400879", priority=True)
        assert e._queue[0] == ("aircraft", "400879")
    asyncio.run(go())


@pytest.mark.parametrize("cs", [None, "", "  ", "BAD/CS", "TOOLONGCALLSIGN"])
def test_bad_callsign_never_looked_up(cs):
    e, _ = make_enricher({})
    assert e.route(cs) == ("unknown", None)
    assert e.queue_length == 0


@pytest.mark.parametrize("h", [None, "~abc123", "xyz123", "12345"])
def test_bad_hex_never_looked_up(h):
    e, _ = make_enricher({})
    assert e.aircraft(h) == ("unknown", None)
    assert e.queue_length == 0


# ---- API --------------------------------------------------------------------------

def live_plane(**kw) -> Plane:
    base = dict(hex="400879", callsign="BAW801", registration=None, type="A319", lat=51.5,
                lon=-0.4, track=90.0, alt_ft=5000, on_ground=False, gs_kt=200.0,
                vrate_fpm=0, squawk=None, category="A3", dist_km=4.2)
    base.update(kw)
    return Plane(**base)


def test_api_plane_found():
    main.cache.put("route", "BAW801", parse_route(ROUTE_OK))
    main.cache.put("aircraft", "400879", parse_aircraft(AC_OK))
    main.state.set_planes([live_plane()])
    c = TestClient(main.app)
    body = c.get("/api/plane/400879").json()
    assert body["route_text"] == "KEF → LHR"
    assert body["airline"] == "British Airways"
    assert body["aircraft"]["registration"] == "G-EUPJ"
    assert body["live"]["alt_ft"] == 5000
    planes = c.get("/api/planes").json()["planes"]
    assert planes[0]["route"]["to"] == "LHR" and planes[0]["route_status"] == "found"


def test_api_plane_route_unknown():
    main.cache.put("route", "GWARX", None)
    main.cache.put("aircraft", "403ff4", None)
    main.state.set_planes([live_plane(hex="403ff4", callsign="GWARX")])
    body = TestClient(main.app).get("/api/plane/403ff4").json()
    assert body["route_text"] == "Route unknown"
    assert body["aircraft"] is None and body["airline"] is None


def test_api_plane_pending_and_404():
    main.state.set_planes([live_plane(hex="abcdef", callsign="NEW123")])
    c = TestClient(main.app)
    assert c.get("/api/plane/abcdef").json()["route_text"] == "Looking up…"
    assert c.get("/api/plane/000001").status_code == 404
