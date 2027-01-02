import base64
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from unittest.mock import Mock

import httpx2
import pytest

from app import remote_access
from app.remote_config import RemoteConfig


ROUTE = "/api/account/remote-access"
LAN = "https://192.168.5.2:8443"
DOMAIN = "homes.example.com"
PUBLIC = f"https://myhome.{DOMAIN}/"
KEY = base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + b"k" * 32).decode("ascii")
CONFIG = dict(control_url=f"https://connect.{DOMAIN}", control_token="a" * 43, gateway_token="b" * 43,
              ssh_host=f"connect.{DOMAIN}", ssh_port=2222, ssh_user="smart-home-tunnel",
              ssh_host_public_key="ssh-ed25519 " + KEY, tunnel_port=23456)


@pytest.fixture
def provisioned(database, monkeypatch):
    for name in ("SMART_HOME_BOX", "SMART_HOME_COMBINED", "SMART_HOME_AUTO_LAN", "SMART_HOME_REMOTE_CAPABLE"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("SMART_HOME_LAN_HOST", "smart-home-12345678.local")
    database.parent.mkdir()
    directory = database.parent / "remote"
    directory.mkdir()
    (directory / "access.json").write_text(json.dumps(CONFIG), encoding="ascii")
    (database.parent / "lan-host").write_text("smart-home-12345678.local\n", encoding="ascii")
    (database.parent / "tls.sha256").write_text(":".join(["AA"] * 32) + "\n", encoding="ascii")
    monkeypatch.setattr(remote_access, "sync_binding", Mock())
    return directory


def test_bind_modify_unbind_and_local_qr(provisioned, browser, owner, monkeypatch):
    server = {"prefix": None, "online": False, "available": True}
    calls = []
    def gateway(request):
        calls.append(request)
        if request.url.path == "/_remote/health":
            assert "authorization" not in request.headers
            return httpx2.Response(204 if server["online"] else 502)
        assert request.url == CONFIG["control_url"] + "/v1/binding"
        assert request.headers["Authorization"] == "Bearer " + CONFIG["control_token"]
        if not server["available"]:
            return httpx2.Response(502)
        if request.method == "PUT":
            choice = json.loads(request.content)["prefix"]
            if choice == "taken":
                return httpx2.Response(409)
            server["prefix"] = choice
        if request.method == "DELETE":
            server["prefix"] = None
        prefix = server["prefix"]
        return httpx2.Response(200, json={"domain": DOMAIN, "prefix": prefix,
                                         "url": f"https://{prefix}.{DOMAIN}/" if prefix else None})

    client = httpx2.Client
    monkeypatch.setattr(remote_access.httpx2, "Client", lambda **kwargs: client(
        **kwargs, transport=httpx2.MockTransport(gateway)))
    with browser(LAN) as admin, browser(LAN) as member:
        for connection in (admin, member):
            connection.headers.update({"X-Forwarded-Proto": "https", "Origin": LAN})
        assert admin.get(ROUTE).status_code == 401
        assert not calls
        assert admin.post("/api/auth/setup", json=owner).status_code == 201
        account = {"username": "member", "password": "family-member-pass"}
        assert admin.post("/api/users", json={**account, "role": "member"}).status_code == 201
        assert member.post("/api/auth/login", json=account).status_code == 200
        assert member.get(ROUTE).status_code == 403
        assert member.put(ROUTE, json={"prefix": "family"}).status_code == 403
        assert not calls
        lan = admin.get("/api/connect").json()
        assert lan["url"] == LAN + "/" and lan["qr"].startswith("data:image/png;base64,")
        assert admin.get(ROUTE).json()["status"] == "unbound"
        assert admin.put(ROUTE, json={"prefix": "invalid.name"}).status_code == 422
        assert admin.put(ROUTE, json={"prefix": "taken"}).status_code == 409
        result = admin.put(ROUTE, json={"prefix": "myhome"}).json()
        assert result["status"] == "offline" and result["url"] == PUBLIC
        assert result["qr"] == remote_access.qr_image(PUBLIC)
        assert json.loads((provisioned / "binding.json").read_text()) == {"prefix": "myhome", "host": f"myhome.{DOMAIN}"}
        server["online"] = True
        assert admin.get(ROUTE).json()["status"] == "online"
        server.update(online=False, available=False)
        assert admin.get(ROUTE).json()["url"] == PUBLIC
        assert admin.delete(ROUTE).status_code == 503
        server["available"] = True
        assert admin.delete(ROUTE).json()["status"] == "unbound"
        assert RemoteConfig.load(provisioned).bound_prefix(provisioned) is None


def test_remote_runtime_renders_only_verified_config_and_clears_binding(provisioned, tmp_path):
    source = Path(__file__).resolve().parents[3] / "deploy" / "product"
    spec = spec_from_file_location("remote_runtime", source / "remote_runtime.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    marker = tmp_path / "public-host"
    nginx = tmp_path / "public.conf"
    nginx.touch()
    runtime = module.RemoteRuntime(source / "public.conf", ["nginx"], data=provisioned, binding=marker, include=nginx)
    cfg = RemoteConfig.load(provisioned)
    command = cfg.ssh_command(provisioned)
    assert "StrictHostKeyChecking=yes" in command
    assert "127.0.0.1:23456:127.0.0.1:8081" in command
    runtime.publish((cfg, f"myhome.{DOMAIN}"), None)
    assert marker.read_text() == f"myhome.{DOMAIN}\n"
    assert "listen 127.0.0.1:8081" in nginx.read_text()
    assert nginx.stat().st_mode & 0o777 == 0o600
    runtime.publish(None, None)
    assert marker.read_text() == nginx.read_text() == ""
    for overrides in ({"control_url": f"https://connect.{DOMAIN}/x"}, {"ssh_host": "-oProxyCommand"},
                      {"gateway_token": 'b;\n"'}, {"tunnel_port": True}):
        with pytest.raises(ValueError):
            RemoteConfig.validate({**CONFIG, **overrides})


def test_only_local_admin_can_submit_self_code(provisioned, browser, owner, monkeypatch):
    monkeypatch.setenv("SMART_HOME_PROVISION_URL", "https://provision.example.net")
    monkeypatch.setattr(remote_access.remote_activation, "tick", lambda directory: 30)
    endpoint = ROUTE + "/activate"
    data = {"code": "S" + "A" * 26}
    with browser(LAN) as admin, browser(LAN) as member:
        for connection in (admin, member):
            connection.headers.update({"X-Forwarded-Proto": "https", "Origin": LAN})
        assert admin.post(endpoint, json=data).status_code == 401
        assert admin.post("/api/auth/setup", json=owner).status_code == 201
        assert admin.post(endpoint, json=data).status_code == 409
        assert RemoteConfig.load(provisioned).control_url == CONFIG["control_url"]
        (provisioned / "access.json").unlink()
        account = {"username": "member", "password": "family-member-pass"}
        assert admin.post("/api/users", json={**account, "role": "member"}).status_code == 201
        assert member.post("/api/auth/login", json=account).status_code == 200
        assert member.post(endpoint, json=data).status_code == 403
        assert admin.get(ROUTE).json()["status"] == "activation_required"
        assert admin.post(endpoint, headers={"Origin": "https://elsewhere.example.com"}, json=data).status_code == 403
        for body in ({"code": "F" + "B" * 26}, {**data, "url": "https://example.org"}):
            response = admin.post(endpoint, json=body)
            assert response.status_code == 422 and body["code"] not in response.text
        assert admin.post(endpoint, json=data).status_code == 202
        result = admin.get(ROUTE)
        assert result.json()["status"] == "activating" and data["code"] not in result.text
        assert admin.post(endpoint, json=data).status_code == 409
        assert admin.put(ROUTE, json={"prefix": "testbox"}).status_code == 409


def test_factory_enrollment_requires_explicit_local_administrator_consent(provisioned, browser, owner, monkeypatch):
    activation = remote_access.remote_activation
    monkeypatch.setenv("SMART_HOME_PROVISION_URL", "https://provision.example.net")
    (provisioned / "access.json").unlink()
    proof = "F" + "A" * 26
    activation.stage(provisioned, proof, factory=True)
    pending = provisioned / "activation.json"
    exchange = Mock(return_value=None)
    monkeypatch.setattr(activation, "exchange", exchange)
    for _ in range(3):
        activation.tick(provisioned)
    exchange.assert_not_called()
    assert activation.state(provisioned) == "factory_ready"
    assert "control_token" not in pending.read_text()
    original = pending.read_bytes()
    endpoint = ROUTE + "/activate-factory"
    data = {"confirm": True}
    with browser(LAN) as admin, browser(LAN) as member:
        for connection in (admin, member):
            connection.headers.update({"X-Forwarded-Proto": "https", "Origin": LAN})
        assert admin.post(endpoint, json=data).status_code == 401
        assert admin.post("/api/auth/setup", json=owner).status_code == 201
        status = admin.get(ROUTE)
        assert status.json()["status"] == "factory_ready" and proof not in status.text
        account = {"username": "member", "password": "family-member-pass"}
        assert admin.post("/api/users", json=account).status_code == 201
        assert member.post("/api/auth/login", json=account).status_code == 200
        assert member.post(endpoint, json=data).status_code == 403
        assert admin.post(endpoint, json=data, headers={"Origin": PUBLIC}).status_code == 403
        for invalid in ({"confirm": False}, {"confirm": 1}, {}, {**data, "code": proof}):
            response = admin.post(endpoint, json=invalid)
            assert response.status_code == 422 and proof not in response.text
        assert pending.read_bytes() == original
        exchange.assert_not_called()
        # Do not let the background worker race the explicit check below.
        tick = activation.tick
        monkeypatch.setattr(activation, "tick", lambda directory: 60)
        result = admin.post(endpoint, json=data)
        assert result.status_code == 202 and result.json()["status"] == "activating"
        assert admin.post(endpoint, json=data).status_code == 409
        assert proof not in result.text
        tick(provisioned)
        exchange.assert_called_once()
        assert activation.state(provisioned) == "factory_failed"


def test_legacy_pending_factory_waits_without_new_registration(provisioned, monkeypatch):
    activation = remote_access.remote_activation
    url = "https://provision.example.net"
    monkeypatch.setenv("SMART_HOME_PROVISION_URL", url)
    (provisioned / "access.json").unlink()
    record = {"code": "F" + "A" * 26, "endpoint": url, "factory": True, "attempt": 1,
              "control_token": "a" * 43, "tunnel_token": "b" * 43}
    exchange = Mock(return_value=None)
    monkeypatch.setattr(activation, "exchange", exchange)
    for fields in ({}, {"consent": 1}, {"consent": "yes"}):
        activation.persist(provisioned / "activation.json", {**record, **fields})
        assert activation.state(provisioned) == "factory_ready"
        activation.tick(provisioned)
        exchange.assert_not_called()
    activation.consent(provisioned)
    activation.tick(provisioned)
    exchange.assert_called_once()


def test_remote_admin_cannot_confirm_factory_activation(provisioned, browser, owner, monkeypatch, tmp_path):
    (provisioned / "access.json").unlink()
    activation = remote_access.remote_activation
    monkeypatch.setenv("SMART_HOME_PROVISION_URL", "https://provision.example.net")
    activation.stage(provisioned, "F" + "A" * 26, factory=True)
    host = "myhome." + DOMAIN
    bound = tmp_path / "bound"
    bound.write_text(host + "\n")
    monkeypatch.setenv("SMART_HOME_PUBLIC_HOST_FILE", str(bound))
    with browser(LAN) as admin, browser("https://" + host) as remote:
        admin.headers.update({"X-Forwarded-Proto": "https", "Origin": LAN})
        assert admin.post("/api/auth/setup", json=owner).status_code == 201
        remote.headers.update({"X-Forwarded-Proto": "https", "X-Smart-Home-Public": "1", "Origin": "https://" + host})
        assert remote.post("/api/auth/login", json=owner).status_code == 200
        assert remote.post(ROUTE + "/activate-factory", json={"confirm": True}).status_code == 403
        assert activation.state(provisioned) == "factory_ready"
