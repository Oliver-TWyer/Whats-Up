import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main, poller
from app.config import load_config
from app.sources.livefeed import parse_response
from app.state import SkyState
from app.views import ACTIVE_S, Views

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "adsblol_point.json").read_text())
HOME = (51.4700, -0.4543)

TOML = """
[home]
lat = 51.0
lon = -0.5
name = "Test house"
[radar]
radius_km = 40
[wow]
[[views]]
id = "lgw"
name = "Gatwick"
label = "LGW"
lat = 51.1537
lon = -0.1821
radius_km = 20
[[views]]
name = "Luton"
label = "LTN"
lat = 51.8747
lon = -0.3683
"""


def write_cfg(tmp_path, text=TOML):
    p = tmp_path / "c.toml"
    p.write_text(text)
    return load_config(p)


# ---- config -----------------------------------------------------------------------

def test_views_from_config(tmp_path):
    cfg = write_cfg(tmp_path)
    assert [v.id for v in cfg.views] == ["home", "lgw", "ltn"]
    home = cfg.views[0]
    assert home.label == "⌂" and home.name == "Test house" and home.radius_km == 40
    assert cfg.views[2].radius_km == 40          # defaults to the radar radius


def test_duplicate_view_rejected(tmp_path):
    with pytest.raises(ValueError):
        write_cfg(tmp_path, TOML + '[[views]]\nid = "lgw"\nlat = 1\nlon = 1\n')


def test_provider_setting(tmp_path):
    assert write_cfg(tmp_path).provider == "adsbfi"                     # default
    cfg = write_cfg(tmp_path, TOML.replace("radius_km = 40", 'radius_km = 40\nprovider = "adsblol"', 1))
    assert cfg.provider == "adsblol"
    with pytest.raises(ValueError):
        write_cfg(tmp_path, TOML.replace("radius_km = 40", 'radius_km = 40\nprovider = "nope"', 1))


def test_no_views_is_fine(tmp_path):
    cfg = write_cfg(tmp_path, TOML.split("[[views]]")[0])
    assert [v.id for v in cfg.views] == ["home"]


# ---- Views ------------------------------------------------------------------------

def test_request_and_expiry(tmp_path):
    async def go():
        v = Views(write_cfg(tmp_path), SkyState())
        view, st = v.request("home")
        assert view.id == "home" and st is v.home_state and not v.wake.is_set()
        assert v.request("nope")[0].id == "home"           # unknown -> home
        view, st = v.request("LGW", now=100)                # case-insensitive
        assert view.id == "lgw" and v.wake.is_set()
        assert [x.id for x, _ in v.active(now=100 + ACTIVE_S)] == ["lgw"]
        assert v.active(now=100 + ACTIVE_S + 1) == []       # nobody looking: dropped
        assert "lgw" not in v.states
    asyncio.run(go())


# ---- fetching around a view, distances from home ---------------------------------

def test_parse_with_centre_measures_from_home():
    far_home = (52.5, 1.0)   # ~110 km away from the fixture's planes
    planes = parse_response(FIXTURE, *far_home, radius_km=40, centre=HOME)
    assert planes                                        # filtered by centre, so kept
    assert all(p.dist_km > 80 for p in planes)           # but distance is from home


def test_poll_once_for_view_uses_view_centre():
    cfg = load_config()
    view = next(v for v in cfg.views if v.id == "lgw")
    seen_urls = []

    def handler(req):
        seen_urls.append(str(req.url))
        return httpx.Response(200, json=FIXTURE)

    st = SkyState()

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            await poller.poll_once(c, cfg, st, view=view)

    asyncio.run(go())
    assert "/lat/51.1537/lon/-0.1821/dist/11" in seen_urls[0]   # 20 km ~ 11 nm around Gatwick
    assert st.updated is not None


# ---- API --------------------------------------------------------------------------

def test_api_config_lists_views():
    body = TestClient(main.app).get("/api/config").json()
    ids = [v["id"] for v in body["views"]]
    assert ids[0] == "home" and len(ids) == len(set(ids))
    assert "view_idle_return_s" in body


def test_api_planes_for_view_and_tap_card():
    from tests.test_wow import plane
    c = TestClient(main.app)
    body = c.get("/api/planes?view=lgw").json()
    assert body["view"] == "lgw" and body["updated"] is None   # not fetched yet
    main.views.states["lgw"].set_planes([plane("777777", dist_km=45.0, callsign="EZY1")])
    body = c.get("/api/planes?view=lgw").json()
    assert [p["hex"] for p in body["planes"]] == ["777777"]
    assert c.get("/api/plane/777777").status_code == 200       # tap card finds it
    assert c.get("/api/planes?view=bogus").json()["view"] == "home"
    main.views.states.clear()
    main.views.last_requested.clear()


def test_poller_spaces_requests_and_keeps_schedules(monkeypatch, tmp_path):
    """Home + a view: requests are spaced out, and a wake-up for a new view
    doesn't re-poll home before its interval."""
    import time as _time

    import app.poller as pmod
    from app.sources import livefeed

    calls = []

    def handler(req):
        calls.append((_time.monotonic(), req.url.path))
        return httpx.Response(200, json=FIXTURE)

    monkeypatch.setattr(livefeed, "make_client",
                        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(pmod, "MIN_GAP_S", 0.2)
    cfg = write_cfg(tmp_path)

    async def go():
        st = SkyState()
        v = Views(cfg, st)
        task = asyncio.create_task(pmod.run(cfg, st, views=v))
        await asyncio.sleep(0.1)          # home fetched
        v.request("lgw")                  # switch view -> wake
        await asyncio.sleep(0.6)
        task.cancel()

    asyncio.run(go())
    paths = [p for _, p in calls]
    assert "/lat/51.0000/lon/-0.5000/" in paths[0]                # home first
    assert "/lat/51.1537/lon/-0.1821/" in paths[1]                # then the view, promptly
    assert len(paths) == 2                                        # home NOT re-polled on wake
