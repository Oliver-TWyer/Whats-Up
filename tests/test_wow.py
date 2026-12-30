import dataclasses

from fastapi.testclient import TestClient

from app import main
from app.geo import is_wow
from app.sources.livefeed import Plane
from app.wow import REARM_S, VANISH_S, WowTracker


def plane(hex_="abc123", dist_km=1.0, alt_ft=3000, on_ground=False, **kw) -> Plane:
    base = dict(hex=hex_, callsign="TEST1", registration=None, type="A320", lat=51.47,
                lon=-0.45, track=90.0, alt_ft=alt_ft, on_ground=on_ground, gs_kt=150.0,
                vrate_fpm=0, squawk=None, category="A3", dist_km=dist_km)
    base.update(kw)
    return Plane(**base)


# ---- is_wow -----------------------------------------------------------------------

def test_is_wow_rules():
    assert is_wow(plane(dist_km=1.9, alt_ft=9999), 2.0, 10000)
    assert is_wow(plane(dist_km=2.0, alt_ft=10000), 2.0, 10000)       # edges count
    assert not is_wow(plane(dist_km=2.1, alt_ft=3000), 2.0, 10000)    # too far
    assert not is_wow(plane(dist_km=1.0, alt_ft=10001), 2.0, 10000)   # too high
    assert not is_wow(plane(alt_ft=0, on_ground=True), 2.0, 10000)    # on the ground
    assert not is_wow(plane(alt_ft=None), 2.0, 10000)                 # unknown altitude


# ---- tracker ----------------------------------------------------------------------

def tracker():
    return WowTracker(2.0, 10000)


def test_fires_once_per_pass():
    t = tracker()
    assert [p.hex for p in t.update([plane(dist_km=1.5)], now=0)] == ["abc123"]
    assert t.update([plane(dist_km=1.0)], now=5) == []     # still in: no re-fire
    assert "abc123" in t.active


def test_hysteresis_no_flicker_at_edge():
    t = tracker()
    t.update([plane(dist_km=1.9)], now=0)
    t.update([plane(dist_km=2.4)], now=5)                    # just outside trigger, inside exit
    assert "abc123" in t.active
    assert t.update([plane(dist_km=1.9)], now=10) == []      # back in: no second alert
    t.update([plane(dist_km=3.1)], now=15)                   # beyond 1.5x -> pass over
    assert "abc123" not in t.active


def test_rearm_after_cooldown():
    t = tracker()
    t.update([plane(dist_km=1.0)], now=0)
    t.update([plane(dist_km=5.0)], now=10)                   # leaves
    assert t.update([plane(dist_km=1.0)], now=20) == []      # circling back too soon
    t.update([plane(dist_km=5.0)], now=30)
    assert len(t.update([plane(dist_km=1.0)], now=REARM_S + 1)) == 1


def test_vanished_plane_dropped():
    t = tracker()
    t.update([plane()], now=0)
    t.update([], now=VANISH_S + 1)
    assert not t.active


def test_current_is_nearest_active():
    t = tracker()
    a, b = plane("aaaaaa", dist_km=1.8), plane("bbbbbb", dist_km=0.6)
    t.update([a, b], now=0)
    p, wp = t.current([a, b])
    assert p.hex == "bbbbbb" and wp.started == 0
    assert t.current([plane("cccccc", dist_km=10)]) is None


# ---- API --------------------------------------------------------------------------

def reset_app():
    main.wow.active.clear()
    main.wow.last_fired.clear()
    main.state.simulated.clear()
    main.state.set_planes([])


def test_simulate_wow_shows_in_api():
    reset_app()
    main.cache.put("route", "BAW801", {
        "airline": "British Airways",
        "origin": {"iata": "KEF", "city": "Reykjavík"},
        "destination": {"iata": "LHR", "city": "London"},
    })
    c = TestClient(main.app)
    r = c.post("/api/debug/simulate-wow?callsign=baw801")
    assert r.status_code == 200 and r.json()["hex"] == "sim001"
    body = c.get("/api/planes").json()
    w = body["wow"]
    assert w["hex"] == "sim001" and w["callsign"] == "BAW801"
    assert w["route"]["to_city"] == "London" and w["airline"] == "British Airways"
    assert w["dist_km"] < 2 and w["event"].startswith("sim001-")
    assert any(p["hex"] == "sim001" and p["wow"] for p in body["planes"])
    # the tap card works for the fake plane too
    assert c.get("/api/plane/sim001").json()["route_text"] == "KEF → LHR"
    reset_app()


def test_simulate_unknown_route():
    reset_app()
    main.cache.put("route", "NOROUTE1", None)
    c = TestClient(main.app)
    c.post("/api/debug/simulate-wow?callsign=NOROUTE1")
    w = c.get("/api/planes").json()["wow"]
    assert w["route"] is None and w["route_status"] == "unknown"
    reset_app()


def test_no_wow_by_default():
    reset_app()
    main.state.set_planes([plane(dist_km=30)])
    assert TestClient(main.app).get("/api/planes").json()["wow"] is None


def test_simulated_plane_expires():
    reset_app()
    p = plane("sim001")
    main.state.simulate(p, seconds=10, now=0)   # expired long ago
    assert main.state.planes == []
    main.state.simulate(dataclasses.replace(p), seconds=60)
    assert [x.hex for x in main.state.planes] == ["sim001"]
    reset_app()
