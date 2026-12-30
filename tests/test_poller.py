import asyncio
import dataclasses
import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app import main, poller
from app.config import load_config
from app.state import SkyState

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "adsblol_point.json").read_text())
CFG = dataclasses.replace(load_config(), home_lat=51.4700, home_lon=-0.4543, radius_km=40)


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def run_poll(handler, cfg=CFG) -> SkyState:
    state = SkyState()

    async def go():
        async with mock_client(handler) as c:
            await poller.poll_once(c, cfg, state)

    asyncio.run(go())
    return state


def test_poll_success_hides_ground():
    state = run_poll(lambda req: httpx.Response(200, json=FIXTURE))
    assert state.updated is not None and state.last_error is None
    assert state.planes and not any(p.on_ground for p in state.planes)
    assert "400a25" not in {p.hex for p in state.planes}  # BAW346 on ground


def test_poll_show_ground():
    cfg = dataclasses.replace(CFG, show_ground=True)
    state = run_poll(lambda req: httpx.Response(200, json=FIXTURE), cfg)
    assert "400a25" in {p.hex for p in state.planes}


def test_poll_http_error_keeps_running():
    state = run_poll(lambda req: httpx.Response(503))
    assert state.last_error and state.consecutive_errors == 1
    assert state.planes == []


def test_poll_bad_json():
    state = run_poll(lambda req: httpx.Response(200, text="not json"))
    assert state.last_error


def test_backoff():
    s = SkyState()
    assert poller.next_delay(CFG, s) == CFG.poll_seconds
    s.consecutive_errors = 10
    assert poller.next_delay(CFG, s) == poller.MAX_BACKOFF_S


def test_api_planes_shape():
    state = run_poll(lambda req: httpx.Response(200, json=FIXTURE))
    main.state.set_planes(state.planes)
    body = TestClient(main.app).get("/api/planes").json()
    assert {"home", "updated", "ok", "planes", "wow"} <= body.keys()
    p = body["planes"][0]
    assert {"hex", "callsign", "lat", "lon", "track", "alt_ft", "gs_kt", "type", "dist_km"} <= p.keys()
