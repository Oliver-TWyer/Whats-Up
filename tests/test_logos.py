import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.logos import LogoCache, airline_code

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100


@pytest.mark.parametrize("route,aircraft,callsign,expected", [
    ({"airline_icao": "BAW"}, None, "BAW801", "BAW"),
    (None, {"operator_icao": "ezy"}, None, "EZY"),          # route unknown: aircraft operator
    (None, None, "EZY12", "EZY"),                            # last resort: callsign prefix
    (None, None, "DLH4AB", "DLH"),
    (None, None, "GWARX", None),                             # private/registration callsign
    (None, None, None, None),
    ({"airline_icao": "B2"}, None, "XYZ", None),             # junk codes ignored
])
def test_airline_code(route, aircraft, callsign, expected):
    assert airline_code(route, aircraft, callsign) == expected


def make_cache(tmp_path, responses):
    calls = []

    def handler(req):
        calls.append(req.url.path.rsplit("/", 1)[-1])
        return responses.get(req.url.path.rsplit("/", 1)[-1], httpx.Response(404, text="404"))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LogoCache(tmp_path, client), calls


def test_download_once_then_cached(tmp_path):
    cache, calls = make_cache(tmp_path, {"BAW.png": httpx.Response(200, content=PNG)})

    async def go():
        p1 = await cache.get("baw")
        p2 = await cache.get("BAW")
        return p1, p2

    p1, p2 = asyncio.run(go())
    assert p1 == p2 == tmp_path / "BAW.png" and p1.read_bytes() == PNG
    assert calls == ["BAW.png"]


def test_missing_remembered(tmp_path):
    cache, calls = make_cache(tmp_path, {})

    async def go():
        return await cache.get("ZZZ"), await cache.get("ZZZ")

    assert asyncio.run(go()) == (None, None)
    assert calls == ["ZZZ.png"] and (tmp_path / "ZZZ.missing").exists()


def test_not_a_png_rejected(tmp_path):
    cache, _ = make_cache(tmp_path, {"ABC.png": httpx.Response(200, text="<html>oops</html>")})
    assert asyncio.run(cache.get("ABC")) is None
    assert not (tmp_path / "ABC.png").exists()


def test_network_error_not_remembered(tmp_path):
    cache, calls = make_cache(tmp_path, {"DLH.png": httpx.Response(503)})

    async def go():
        return await cache.get("DLH"), await cache.get("DLH")

    assert asyncio.run(go()) == (None, None)
    assert len(calls) == 2                     # retried, not cached as missing


@pytest.mark.parametrize("code", ["", "BA", "BAWX", "B4W", "../x"])
def test_bad_codes_never_fetched(tmp_path, code):
    cache, calls = make_cache(tmp_path, {})
    assert asyncio.run(cache.get(code)) is None and calls == []


def test_logo_endpoint(tmp_path, monkeypatch):
    cache, _ = make_cache(tmp_path, {"EZY.png": httpx.Response(200, content=PNG)})
    monkeypatch.setattr(main, "logos", cache)
    c = TestClient(main.app)
    r = c.get("/api/logo/EZY")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content == PNG
    assert c.get("/api/logo/ZZZ").status_code == 404


def test_plane_detail_has_logo_url():
    from tests.test_wow import plane
    main.state.set_planes([plane("4ca739", callsign="EZY12")])
    main.cache.put("route", "EZY12", None)
    main.cache.put("aircraft", "4ca739", None)
    body = TestClient(main.app).get("/api/plane/4ca739").json()
    assert body["airline_icao"] == "EZY" and body["logo_url"] == "/api/logo/EZY"
    main.state.set_planes([])
