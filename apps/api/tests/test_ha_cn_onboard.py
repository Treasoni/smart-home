"""Exercise interrupted lab onboarding without a network or an HA installation."""

from http.client import RemoteDisconnected
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl

import pytest


SPEC = spec_from_file_location("cn_onboard", Path(__file__).resolve().parents[3] / "tests/ha_cn/onboard.py")
onboard = module_from_spec(SPEC)
SPEC.loader.exec_module(onboard)
BASE = "http://ha:8123"
STATUS = "/api/onboarding"


class Lab:
    def __init__(self, state):
        self.state = state
        self.done = []
        self.calls = []
        self.drop_after = []
        self.restarted = False
        self.refresh_revoked = False

    def run(self):
        return onboard.bootstrap(BASE, self.state, claimed=True)

    def connect(self, host, timeout):
        assert host == "ha:8123" and timeout > 0
        return self

    def close(self):
        pass

    def request(self, method, path, body, headers):
        self.calls.append(path)
        if path == STATUS:
            assert method == "GET" and not body and not headers
            steps = ["user", "core_config", "analytics", "integration"]
            rows = [{"step": step, "done": step in self.done} for step in steps]
            self.response = (404, None) if self.restarted else (200, rows)
            return
        assert method == "POST"
        if path == "/auth/token":
            assert headers == {"Content-Type": "application/x-www-form-urlencoded"}
            data = dict(parse_qsl(body.decode()))
            assert data.pop("client_id") == BASE + "/"
            if data["grant_type"] == "refresh_token":
                assert data == {"grant_type": "refresh_token", "refresh_token": "lab-refresh"}
                self.response = (400, {"error": "lab-refresh"}) if self.refresh_revoked else (
                    200, {"access_token": "second"}
                )
            else:
                assert data == {"grant_type": "authorization_code", "code": "test-code"}
                self.response = 200, {"access_token": "first", "refresh_token": "lab-refresh"}
            return

        assert headers["Content-Type"] == "application/json"
        data = json.loads(body)
        if path == STATUS + "/users":
            assert not self.done and data["client_id"] == BASE + "/"
            self.owner = json.loads(self.state.read_bytes())
            assert data["language"] == "zh-Hans" and data["name"]
            assert self.owner == {key: data[key] for key in ("username", "password")}
            self.done.append("user")
            self.response = 200, {"auth_code": "test-code"}
        elif path == "/auth/login_flow":
            assert data == {**onboard.REDIRECT, "handler": ["homeassistant", None]}
            self.response = 200, {"flow_id": "test-flow", "step_id": "init", "type": "form"}
        elif path == "/auth/login_flow/test-flow":
            assert data == {**self.owner, "client_id": BASE + "/"}
            self.response = 200, {"type": "create_entry", "result": "test-code"}
        else:
            step = ("core_config", "analytics", "integration")[len(self.done) - 1]
            assert path == f"{STATUS}/{step}"
            assert headers["Authorization"] in ("Bearer first", "Bearer second")
            assert data == (onboard.REDIRECT if step == "integration" else {})
            self.done.append(step)
            self.response = 200, {"auth_code": "unused"} if step == "integration" else {}

    def getresponse(self):
        if self.drop_after and self.calls[-1] == self.drop_after[0]:
            self.drop_after.pop(0)
            raise RemoteDisconnected("do not expose lab secrets")
        status, data = self.response
        return SimpleNamespace(status=status, read=lambda size: json.dumps(data).encode()[:size])


@pytest.fixture
def lab(tmp_path, monkeypatch):
    lab = Lab(tmp_path / "private" / "ha.json")
    monkeypatch.setattr(onboard, "HTTPConnection", lab.connect)
    return lab


@pytest.mark.parametrize("drop", [
    None, STATUS + "/users", "/auth/token", STATUS + "/core_config",
    STATUS + "/analytics", STATUS + "/integration",
])
def test_complete_resume_and_refresh(lab, drop):
    lab.drop_after = [drop] if drop else []
    assert lab.run() in ("first", "second")
    assert not lab.drop_after and lab.done == list(onboard.STEPS)
    assert lab.state.stat().st_mode & 0o777 == 0o600
    assert json.loads(lab.state.read_bytes()) == {"refresh_token": "lab-refresh"}
    lab.restarted = True
    assert lab.run() == "second"
    assert lab.calls[-2:] == [STATUS, "/auth/token"]
    assert lab.calls.count(STATUS + "/users") == 1


def test_persistent_interruption_keeps_progress_and_does_not_expose_secrets(lab):
    lab.drop_after = [STATUS + "/core_config", STATUS]
    with pytest.raises(onboard.OnboardingError) as error:
        lab.run()
    assert "lab secrets" not in str(error.value) and "lab-refresh" not in str(error.value)
    assert lab.run() == "second"
    assert lab.calls.count(STATUS + "/core_config") == 1


@pytest.mark.parametrize(("base", "claimed"), [(BASE, False), ("http://other:8123", True), (BASE, 1)])
def test_only_claimed_disposable_target(lab, base, claimed):
    with pytest.raises(onboard.OnboardingError):
        onboard.bootstrap(base, lab.state, claimed=claimed)
    assert not lab.calls and not lab.state.exists()


@pytest.mark.parametrize("restarted", [True, False])
def test_foreign_owner_cannot_be_claimed(lab, restarted):
    lab.done = ["user"]
    lab.restarted = restarted
    with pytest.raises(onboard.OnboardingError):
        lab.run()
    assert lab.calls == [STATUS] and not lab.state.exists()


def test_revocation_and_ha_reset_never_recreate_owner(lab):
    lab.run()
    lab.refresh_revoked = True
    with pytest.raises(onboard.OnboardingError, match="HTTP 400") as error:
        lab.run()
    assert "lab-refresh" not in str(error.value)
    lab.done.clear()
    with pytest.raises(onboard.OnboardingError):
        lab.run()
    assert lab.calls[-1] == STATUS and lab.calls.count(STATUS + "/users") == 1


@pytest.mark.parametrize("invalid", ["symlink", "public", "corrupt"])
def test_invalid_credentials_are_never_used_or_replaced(lab, invalid):
    lab.state.parent.mkdir(mode=0o700)
    if invalid == "symlink":
        lab.state.symlink_to(lab.state.parent / "missing")
    else:
        lab.state.write_text("bad file")
        lab.state.chmod(0o644 if invalid == "public" else 0o600)
    with pytest.raises(onboard.OnboardingError):
        lab.run()
    assert not lab.calls
