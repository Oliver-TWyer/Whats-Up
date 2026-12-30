"""Device info panel, recent messages, saved prefs (theme), "Search this area"."""
import logging

import pytest
from fastapi.testclient import TestClient

from app import main, sysinfo
from app.messages import RecentMessages
from app.prefs import Prefs
from app.views import AREA_MAX_KM, MAX_AREAS, Views, area_id

client = TestClient(main.app)


# ---- recent messages ----------------------------------------------------------------

def test_recent_messages_keeps_warnings_newest_first():
    rm = RecentMessages(maxlen=3)
    log = logging.getLogger("test.recent")
    log.addHandler(rm)
    try:
        log.info("ignored")
        for i in range(4):
            log.warning("feed failed %d", i)
    finally:
        log.removeHandler(rm)
    got = rm.recent(10)
    assert [m["text"] for m in got] == ["feed failed 3", "feed failed 2", "feed failed 1"]
    assert got[0]["level"] == "warning"


def test_throttle_bits_in_words():
    assert sysinfo.describe_throttled(0) == []
    assert sysinfo.describe_throttled(0x50005) == [
        "Under-voltage now", "Throttled now", "Under-voltage since boot", "Throttled since boot"]


def test_system_info_endpoint_has_panel_fields():
    body = client.get("/api/system/info").json()
    for key in ("ips", "ssh", "wifi", "wifi_signal", "power_warnings", "disk_free_gb",
                "feed_error", "weather_updated", "messages", "server_started"):
        assert key in body, key
    assert isinstance(body["messages"], list)


# ---- prefs --------------------------------------------------------------------------

def test_prefs_default_save_and_reload(tmp_path):
    p = Prefs(tmp_path / "prefs.json")
    assert p.values == {"theme": "dark"}
    p.update({"theme": "light"})
    assert Prefs(tmp_path / "prefs.json").values["theme"] == "light"


def test_prefs_rejects_bad_values(tmp_path):
    p = Prefs(tmp_path / "prefs.json")
    with pytest.raises(ValueError):
        p.update({"theme": "purple"})
    with pytest.raises(ValueError):
        p.update({"unknown": "x"})
    (tmp_path / "bad.json").write_text("{nope")
    assert Prefs(tmp_path / "bad.json").values == {"theme": "dark"}   # unreadable file ignored


def test_prefs_api(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "prefs", Prefs(tmp_path / "prefs.json"))
    assert client.get("/api/prefs").json() == {"theme": "dark"}
    assert client.post("/api/prefs", json={"theme": "light"}).json() == {"theme": "light"}
    assert client.get("/api/config").json()["prefs"] == {"theme": "light"}
    assert client.post("/api/prefs", json={"theme": "pink"}).status_code == 400


# ---- "Search this area" -----------------------------------------------------------------

def test_area_view_is_clamped_and_named():
    views = Views(main.config, main.state)
    v = views.area(51.123456, -0.5, 500)
    assert v.radius_km == AREA_MAX_KM
    assert v.id == area_id(51.123, -0.5, AREA_MAX_KM) == "area:51.123,-0.500,40"
    assert v.name == "This area"
    assert views.area(51.1234, -0.5, 500) is v        # same place -> same view
    with pytest.raises(ValueError):
        views.area(95, 0, 10)


def test_area_views_are_capped_and_expire():
    views = Views(main.config, main.state)
    ids = []
    for i in range(MAX_AREAS + 2):
        v = views.area(51.0 + i / 10, 0.0, 10)
        views.request(v.id, now=1000 + i, view=v)
        ids.append(v.id)
    areas = [k for k in views.by_id if k.startswith("area:")]
    assert len(areas) == MAX_AREAS and ids[-1] in areas and ids[0] not in areas
    assert views.active(now=1000 + MAX_AREAS + 2) and not views.active(now=10_000)
    assert not [k for k in views.by_id if k.startswith("area:")]   # forgotten once unwatched


def test_planes_api_area():
    r = client.get("/api/planes", params={"view": "area", "lat": "51.300", "lon": "-0.100", "r": 12})
    assert r.status_code == 200
    assert r.json()["view"] == "area:51.300,-0.100,12"
    assert client.get("/api/planes", params={"view": "area"}).status_code == 400
    assert client.get("/api/planes", params={"view": "area", "lat": 99, "lon": 0, "r": 9}).status_code == 400
