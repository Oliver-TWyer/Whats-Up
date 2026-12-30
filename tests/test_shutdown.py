import dataclasses

from fastapi.testclient import TestClient

from app import main


def test_disabled_by_default():
    assert main.config.allow_shutdown is False          # dev PC: never
    c = TestClient(main.app)
    assert c.get("/api/config").json()["can_shutdown"] is False
    assert c.post("/api/system/shutdown").status_code == 403
    assert c.post("/api/system/reboot").status_code == 403


def test_enabled_but_not_from_the_pi_itself(monkeypatch):
    monkeypatch.setattr(main, "config", dataclasses.replace(main.config, allow_shutdown=True))
    # TestClient's address is "testclient", i.e. some other device on the network
    c = TestClient(main.app)
    for action in ("shutdown", "reboot"):
        r = c.post(f"/api/system/{action}")
        assert r.status_code == 403 and "display itself" in r.text


def test_enabled_and_local_runs_the_command(monkeypatch):
    monkeypatch.setattr(main, "config", dataclasses.replace(main.config, allow_shutdown=True))
    monkeypatch.setattr(main, "LOCAL_CLIENTS", {"testclient"})
    monkeypatch.setattr(main, "POWER_CMDS", {"shutdown": ["true"], "reboot": ["true"]})  # harmless
    with TestClient(main.app) as c:
        assert c.post("/api/system/shutdown").json() == {"ok": True, "action": "shutdown"}
        assert c.post("/api/system/reboot").json() == {"ok": True, "action": "reboot"}
        assert c.post("/api/system/selfdestruct").status_code == 404
        assert c.get("/api/config").json()["can_shutdown"] is True


def test_system_info_shape():
    body = TestClient(main.app).get("/api/system/info").json()
    assert {"hostname", "user", "ips", "ssh", "wifi", "uptime_s", "temp_c",
            "mem_available_mb", "planes", "feed_updated", "provider"} <= body.keys()
    assert isinstance(body["ips"], list)
    if body["ips"]:
        assert body["ssh"] == f"ssh {body['user']}@{body['ips'][0]}"
