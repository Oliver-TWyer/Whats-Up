from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_index():
    r = client.get("/")
    assert r.status_code == 200
    assert "WhatsUp" in r.text
    assert "/static/app.js" in r.text


def test_static_assets_served():
    for path in ["/static/app.js", "/static/style.css",
                 "/static/vendor/leaflet/leaflet.js", "/static/vendor/leaflet/leaflet.css"]:
        assert client.get(path).status_code == 200, path


def test_api_config():
    r = client.get("/api/config")
    assert r.status_code == 200
    body = r.json()
    assert {"home", "radius_km", "wow", "tile_url", "weather_name"} <= body.keys()
    assert -90 <= body["home"]["lat"] <= 90
