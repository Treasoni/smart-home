"""Exercise the isolated upgrade probe against the actual API, without contacting HA."""

import importlib.util
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import ha, ha_client, ha_events
from app.ha_client import Device, Entity, HAError, Snapshot

spec = importlib.util.spec_from_file_location("cn_hub", Path(__file__).resolve().parents[3] / "tests/ha_cn/hub.py")
hub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hub)


@pytest.fixture
def lab(browser, monkeypatch, tmp_path):
    tests = SimpleNamespace(token="first-test-token", state=tmp_path / "hub.json", commands=[], fault=None)
    lamp = Entity(entity_id=hub.LIGHT, name="灯", device_id="device", state="off", can_control=True)
    snapshot = Snapshot(version="test", devices=[Device(id="device", name="灯")], entities=[lamp])

    async def fetch(url, token):
        assert url == hub.HA
        if tests.fault == "offline":
            raise HAError("offline", "断开")
        if token != tests.token:
            raise HAError("auth_failed", "过期")
        if tests.fault == "unavailable":
            absent = lamp.model_copy(update={"state": "unavailable", "can_control": False})
            return snapshot.model_copy(update={"entities": [absent]})
        if tests.fault == "missing":
            return Snapshot(version=snapshot.version, devices=[], entities=[])
        return snapshot

    async def control(url, token, entity_id, state, authorize, **kwargs):
        assert entity_id == hub.LIGHT
        await authorize(await fetch(url, token))
        tests.commands.append(state)
        lamp.state = state
        return snapshot

    monkeypatch.setattr(ha_events, "listen", AsyncMock(return_value=None))
    monkeypatch.setattr(ha, "refresh_loop", AsyncMock(return_value=None))
    monkeypatch.setattr(ha_client, "fetch_snapshot", fetch)
    monkeypatch.setattr(ha_client, "set_light", control)

    class Connection:
        def __init__(self, target, timeout):
            self.target = target

        def request(self, method, path, body, headers):
            if self.target == "ha:8123":
                assert (method, path) == ("GET", "/api/states/light.cn_probe")
                assert headers == {"Authorization": f"Bearer {tests.token}"}
                state = "unavailable" if tests.fault == "wrong_report" else lamp.state
                data = {"state": state, "attributes": {"probe_version": "1.0.0"}}
                self.response = BytesIO(json.dumps(data).encode())
                self.response.status = 200
            else:
                assert self.target == "127.0.0.1:8080" and "Authorization" not in headers
                client.cookies.clear()  # Each probe has to supply its own session.
                response = client.request(method, path, content=body, headers=headers)
                self.response = BytesIO(response.content)
                self.response.status = response.status_code
                self.response.getheader = response.headers.get

        def getresponse(self):
            return self.response

        def close(self):
            self.response.close()

    monkeypatch.setattr(hub, "HTTPConnection", Connection)
    with browser("http://127.0.0.1:8080") as client:
        tests.client = client
        yield tests


def test_reconnect_keeps_ids_and_can_renew_expired_token(lab):
    report = hub.check(lab.token, lab.state, initial=True)
    assert lab.state.stat().st_mode & 0o077 == 0
    assert lab.token not in lab.state.read_text()
    assert json.loads(lab.state.read_text())["login"]["password"] not in json.dumps(report)
    assert lab.commands == ["on", "off"]
    lab.token = "new-test-token"
    assert hub.check(lab.token, lab.state, initial=False) == report
    assert lab.commands == ["on", "off"] * 2
    with pytest.raises(RuntimeError, match="首次设置状态"):
        hub.check(lab.token, lab.state, initial=True)


def test_restore_never_repairs_a_lost_binding_or_uses_a_cached_snapshot(lab):
    hub.check(lab.token, lab.state, initial=True)
    lab.fault = "offline"
    with pytest.raises(RuntimeError, match="同步未成功"):
        hub.check(lab.token, lab.state, initial=False)
    lab.fault = None
    original = json.loads(lab.state.read_text())
    original["binding"]["id"] = "lost"
    lab.state.write_text(json.dumps(original))
    with pytest.raises(RuntimeError, match="原设备绑定"):
        hub.check(lab.token, lab.state, initial=False)
    assert lab.commands == ["on", "off"]


def test_control_checks_live_ha_state_without_replaying_the_write(lab):
    lab.fault = "wrong_report"
    with pytest.raises(RuntimeError, match="回报"):
        hub.check(lab.token, lab.state, initial=True)
    assert lab.commands == ["on"]


def _verify_household(lab, original):
    """Check a fresh session against the API, independently of the probe's file."""
    client = lab.client
    client.cookies.clear()
    assert client.get("/api/auth/session").json()["setup_required"] is False
    assert client.post("/api/auth/login", json=original["login"]).json()["id"] == original["user_id"]
    assert client.get("/api/rooms").json() == [original["room"]]
    connection = client.get("/api/ha").json()
    assert connection["url"] == hub.HA
    bindings = client.get("/api/bindings", params={"config_version": connection["config_version"]})
    assert bindings.json() == [original["binding"]]
    return connection


def test_expired_credentials_survive_failed_renewal_and_recover_in_place(lab):
    report = hub.check(lab.token, lab.state, initial=True)
    original = json.loads(lab.state.read_text())
    version = _verify_household(lab, original)["config_version"]
    expired = lab.token
    lab.token = "renewed-test-token"
    with pytest.raises(RuntimeError, match=r"PUT /api/ha.*502"):
        hub.check(expired, lab.state, initial=False)
    failed = _verify_household(lab, original)
    assert failed["status"] == "auth_failed" and failed["config_version"] == version
    assert lab.commands == ["on", "off"]

    assert hub.check(lab.token, lab.state, initial=False) == report
    renewed = _verify_household(lab, original)
    assert renewed["status"] == "connected" and renewed["config_version"] > version
    # A subsequent sync must use the updated persisted credential, without another PUT.
    assert lab.client.post("/api/ha/sync").json()["status"] == "connected"
    assert lab.commands == ["on", "off"] * 2


@pytest.mark.parametrize("fault", ["unavailable", "missing"])
def test_temporary_lamp_loss_preserves_family_and_does_not_rebind(lab, fault):
    report = hub.check(lab.token, lab.state, initial=True)
    original = json.loads(lab.state.read_text())
    version = _verify_household(lab, original)["config_version"]
    lab.fault = fault
    with pytest.raises(RuntimeError, match="未找到可控"):
        hub.check(lab.token, lab.state, initial=False)
    current = _verify_household(lab, original)
    assert current["status"] == "connected" and current["config_version"] == version
    endpoint = f"/api/rooms/{report['room_id']}/devices/{report['binding_id']}/control"
    result = lab.client.post(endpoint, json={"entity_id": hub.LIGHT, "state": "on"})
    assert result.status_code == (409 if fault == "unavailable" else 404)
    assert lab.commands == ["on", "off"]

    lab.fault = None
    assert hub.check(lab.token, lab.state, initial=False) == report
    assert _verify_household(lab, original)["config_version"] == version
    assert lab.commands == ["on", "off"] * 2
