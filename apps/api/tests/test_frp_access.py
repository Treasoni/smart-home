from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import secrets
import sqlite3
import tomllib
from types import SimpleNamespace

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from fastapi.testclient import TestClient
import httpx2
import pytest

from app import remote_access
from app.remote_config import FrpConfig, RemoteConfig
from deploy.remote.frp import main


SERVER = "frps.example.net"
DOMAIN = "devices.example.net"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.delenv("PUBLIC_IPV4", raising=False)
    return main.Registry(tmp_path / "provision.db", DOMAIN, SERVER)


@pytest.fixture
def cert():
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    issuer = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, SERVER)])
    certificate = (x509.CertificateBuilder().subject_name(issuer).issuer_name(issuer)
                   .serial_number(x509.random_serial_number()).public_key(key.public_key())
                   .not_valid_before(now).not_valid_after(now + timedelta(days=1))
                   .add_extension(x509.SubjectAlternativeName([x509.DNSName(SERVER)]), critical=False)
                   .sign(key, hashes.SHA256()))
    return certificate.public_bytes(serialization.Encoding.PEM).decode()


@pytest.fixture
def install(db, cert):
    return db.issue("serial-1", secrets.token_hex(32), cert)


def auth(instance):
    return {"Authorization": "Bearer " + instance["control_token"]}


def test_direct_subdomain_uses_the_same_control_and_tunnel_hosts(tmp_path, cert, monkeypatch):
    monkeypatch.delenv("PUBLIC_IPV4", raising=False)
    path = tmp_path / "registry.sqlite"
    registry = main.Registry(path, "example.net", SERVER)
    installation = registry.issue("site-01", secrets.token_hex(32), cert)
    cfg = RemoteConfig.validate(installation)
    assert cfg.control_url == "https://provision.example.net"
    assert cfg.server_addr == SERVER
    with TestClient(main.create_app(registry)) as api:
        for reserved in ("provision", "frps", "www", "devices"):
            assert api.put("/v1/binding", headers=auth(installation), json={"prefix": reserved}).status_code == 422
        bound = api.put("/v1/binding", headers=auth(installation), json={"prefix": "our-home"})
        assert bound.json()["url"] == "https://our-home.example.net/"
        assert api.get("/tls/ask?domain=our-home.example.net").status_code == 204
        for invalid in ("example.net", "frps.example.net", "our-home.devices.example.net"):
            assert api.get("/tls/ask?domain=" + invalid).status_code == 404
        assert registry.route("our-home.example.net") == cfg.gateway_token
    with pytest.raises(ValueError, match="基域名"):
        main.Registry(path, DOMAIN, SERVER)
    assert main.Registry(path, "example.net", SERVER).route("our-home.example.net") == cfg.gateway_token


def test_frp_import_does_not_require_ssh_and_enforces_instance(db, install, tmp_path, monkeypatch, cert, capsys):
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "hub.sqlite"))
    def provision(config):
        monkeypatch.setattr(remote_access.sys, "stdin", SimpleNamespace(buffer=BytesIO(json.dumps(config).encode())))
        remote_access.provision("provision")

    provision(install)
    directory = tmp_path / "remote"
    cfg = RemoteConfig.load(directory)
    assert cfg.control_token not in capsys.readouterr().out
    assert (directory / "access.json").stat().st_mode & 0o777 == 0o600
    assert not (directory / "known_hosts").exists()
    cfg.save_binding(directory, "living")
    other = db.issue("serial-2", install["frp_token"], cert)
    with pytest.raises(ValueError, match="取消"):
        provision(other)
    assert RemoteConfig.load(directory) == cfg

    def disabled(request):
        assert request.url == cfg.control_url + "/v1/binding"
        assert request.headers["authorization"] == "Bearer " + cfg.control_token
        return httpx2.Response(401)

    client = httpx2.Client
    monkeypatch.setattr(remote_access.httpx2, "Client", lambda **kwargs: client(
        **kwargs, transport=httpx2.MockTransport(disabled)))
    remote_access.sync_binding(directory)
    assert cfg.bound_prefix(directory) is None
    provision(other)
    assert RemoteConfig.load(directory) == RemoteConfig.validate(other)


def test_config_parses_pinned_frpc_and_strict_addresses(install, tmp_path):
    cfg = RemoteConfig.validate(install)
    assert isinstance(cfg, FrpConfig)
    assert cfg.control_url == "https://provision.example.net"
    assert cfg.tunnel_token not in repr(cfg)
    cfg.save_binding(tmp_path, "family")
    host = cfg.bound_prefix(tmp_path) + "." + cfg.domain
    rendered = tomllib.loads(cfg.frpc_config(host, tmp_path / "ca.crt"))
    assert rendered["proxies"] == [dict(name="web", type="http", localIP="127.0.0.1", localPort=8081,
                                        subdomain="family")]
    assert rendered["transport"]["tls"] == dict(enable=True, serverName=SERVER, trustedCaFile=str(tmp_path / "ca.crt"))
    assert "webServer" not in rendered
    assert rendered["metadatas"]["device_token"] == cfg.tunnel_token
    assert cfg.control_token not in str(rendered) and cfg.gateway_token not in str(rendered)
    with pytest.raises(ValueError):
        cfg.frpc_config("family.other.test", tmp_path / "ca.crt")
    for override in ({"server_addr": "evil.example.net"}, {"control_url": "https://provision.example.net/private"},
                     {"domain": "other.example.net"}, {"device_id": 'dev_"bad'}, {"server_port": 80},
                     {"server_ca": "bad"}, {"gateway_token": cfg.tunnel_token}, {"tunnel_token": 'bad"'},
                     {"frp_token": "x" * 60 + "\n"}, {"local_port": 22}, {"transport": "unknown"}):
        with pytest.raises(ValueError):
            RemoteConfig.validate({**install, **override})


def test_private_binding_revoke_and_on_demand_tls(db, install, monkeypatch):
    with TestClient(main.create_app(db)) as api:
        authz = auth(install)
        path = "/v1/binding"
        host = "living." + DOMAIN
        route = {"X-Smart-Home-Original-Host": host}
        ask = "/tls/ask?domain="
        assert api.get("/docs").status_code == 404
        assert api.get(path).status_code == 401
        assert api.delete(path).status_code == 401
        assert api.put(path, headers=authz, json={"prefix": "admin"}).status_code == 422
        assert api.put(path, headers=authz, json={"prefix": "provision"}).status_code == 422
        assert api.get(ask + host).status_code == 404
        assert api.get(ask + "provision.example.net").status_code == 204
        assert api.get(path, headers=authz).json() == dict(prefix=None, domain=DOMAIN, url=None)
        assert api.put(path, json={"prefix": "living"}, headers=authz).json() == dict(
            prefix="living", domain=DOMAIN, url="https://" + host + "/")
        assert api.get(ask + host).status_code == 204
        for invalid in ("abc." + host, host + ".example.net", host + ":8443", host.upper(), "www." + DOMAIN):
            assert api.get(ask + invalid).status_code == 404
        monkeypatch.setenv("PUBLIC_IPV4", "192.0.2.1")
        answers = ["192.0.2.1", "192.0.2.2"]
        monkeypatch.setattr(main.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (ip, 443)) for ip in answers])
        assert api.get(ask + host).status_code == 403
        answers.pop()
        assert api.get(ask + host).status_code == 204
        assert api.get("/_route", headers=route).headers[main.GATEWAY] == install["gateway_token"]
        assert api.get(path, headers=authz).headers["Cache-Control"] == "no-store"
        assert api.put(path, json={"prefix": "other"}, headers=authz).status_code == 200
        assert api.get("/_route", headers=route).status_code == 404
        assert api.put(path, json={"prefix": "living"}, headers=authz).status_code == 409
        assert api.delete(path, headers=authz).json()["prefix"] is None
        assert api.get(ask + "other." + DOMAIN).status_code == 404
        assert api.put(path, json={"prefix": "third"}, headers=authz).status_code == 200
        db.revoke("serial-1")
        assert api.get(ask + "third." + DOMAIN).status_code == 404
        assert api.get(path, headers=authz).status_code == 401


def test_manual_claim_never_trusts_owner_and_no_credentials_in_response(db, install, cert):
    other = db.issue("serial-2", install["frp_token"], cert)
    device = install["device_id"]
    headers = {"X-Claim-Code": install["control_token"]}
    wrong = {"X-Claim-Code": other["control_token"]}
    with TestClient(main.create_app(db)) as api:
        path = "/v1/devices/"
        assert api.get(path + "serial-1/config", headers=headers).status_code == 404
        body = dict(serial="serial-1", claim_code=install["control_token"], name="my-room")
        invalid = api.post(path + "claim", json={**body, "owner_id": "other"})
        assert invalid.status_code == 422 and body["claim_code"] not in invalid.text
        assert api.post(path + "claim", json={**body, "serial": "serial-2"}).status_code == 401
        result = api.post(path + "claim", json=body)
        assert result.status_code == 201 and result.json()["device_id"] == device
        assert result.json()["local_port"] == 8081
        assert api.get(path + "serial-1/config", headers=headers).json() == result.json()
        assert all(v not in result.text for k, v in install.items() if k.endswith("token"))
        for bad in ({}, wrong):
            assert api.post(path + device + "/rename", headers=bad, json={"new_name": "new"}).status_code == 401
            assert api.delete(path + device + "/name", headers=bad).status_code == 401
        assert api.post(path + device + "/rename", headers=headers, json={"new_name": "new"}).status_code == 200
        assert api.delete(path + device + "/name", headers=headers).status_code == 200
    with db.database() as conn:
        row = conn.execute("SELECT owner_id,claim_code_hash FROM devices WHERE serial='serial-1'").fetchone()
        assert row["owner_id"] == device and row["claim_code_hash"] != body["claim_code"]


def test_frps_plugin_scopes_login_and_proxy(db, install, cert):
    login = {"user": install["device_id"], "client_id": install["device_id"],
             "metas": {"device_token": install["tunnel_token"]}}
    proxy = {"user": login, "proxy_type": "http", "subdomain": "home", "proxy_name": login["user"] + ".web"}
    assert not db.permit("Login", login)
    db.binding(install["control_token"], "PUT", "home")
    with TestClient(main.create_app(db)) as api:
        for op, content in (("Login", login), ("NewProxy", proxy)):
            result = api.post("/_frps?op=" + op, json={"op": op, "content": content})
            assert result.json() == {"reject": False, "unchange": True}
        assert api.post("/_frps?op=NewProxy", json={"op": "Login", "content": login}).json()["reject"]
    other = db.issue("serial-2", install["frp_token"], cert)
    assert not db.permit("Login", {**login, "metas": {"device_token": other["tunnel_token"]}})
    for bad in ({"subdomain": "somebody"}, {"proxy_type": "tcp"}, {"proxy_name": "other.web"},
                {"group": "mix"}, {"custom_domains": ["example.net"]}, {"locations": ["/"]},
                {"user": {"user": "other", "metas": login["metas"]}}, {"headers": {"Host": "other"}}):
        assert not db.permit("NewProxy", {**proxy, **bad})
    db.binding(install["control_token"], "PUT", "next")
    assert not db.permit("NewProxy", proxy)
    db.revoke("serial-1")
    assert not db.permit("Login", login)


def test_name_exclusivity_and_restart(db, install, cert):
    other = db.issue("serial-2", install["frp_token"], cert)
    def bind(config):
        try:
            return db.binding(config["control_token"], "PUT", "same")["prefix"]
        except HTTPException as exc:
            return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(bind, (install, other)))
    assert set(results) == {"same", 409}
    assert main.Registry(db.path, DOMAIN, SERVER).route("same." + DOMAIN) == (install, other)[results.index("same")]["gateway_token"]
    with pytest.raises(ValueError):
        main.Registry(db.path, "example.net", SERVER)
    with pytest.raises(sqlite3.IntegrityError):
        db.issue("serial-1", install["frp_token"], cert)


def test_rate_limit_and_retired_domain(db, install, cert):
    with TestClient(main.create_app(db)) as api:
        for _ in range(15):
            assert api.get("/v1/binding").status_code == 401
        assert api.get("/v1/binding").status_code == 429
        assert api.get("/v1/binding", headers={**auth(install), "X-Device-Source": "new"}).status_code == 200
    for name in ("one", "two", "three", "four", "five"):
        db.binding(install["control_token"], "PUT", name)
    with pytest.raises(HTTPException) as caught:
        db.binding(install["control_token"], "PUT", "six")
    assert caught.value.status_code == 429
    db.binding(install["control_token"], "DELETE")
    with db.database(True) as conn:
        conn.execute("UPDATE names SET released_at=datetime('now','-10 days')")
    other = db.issue("serial-2", install["frp_token"], cert)
    with pytest.raises(HTTPException) as caught:
        db.binding(other["control_token"], "PUT", "one")
    assert caught.value.status_code == 409


def test_batch_codes_concurrent_activation_and_recovery(db, cert, tmp_path):
    folder = tmp_path / "out"
    db.codes("factory", 3, folder)
    files = list(folder.iterdir())
    assert len(files) == 3 and folder.stat().st_mode & 0o777 == 0o700
    for path in files:
        assert path.stat().st_mode & 0o777 == 0o600
        assert db.status(path.stem) == "pending"
        assert path.read_bytes().strip() not in db.path.read_bytes()
    code, second, unused = [path.read_text().strip().replace("-", "") for path in files]
    assert len({code, second, unused}) == 3
    with pytest.raises(sqlite3.IntegrityError):
        db.issue(files[0].stem, secrets.token_hex(32), cert)
    token = secrets.token_hex(32)
    proof = [(secrets.token_urlsafe(32), secrets.token_urlsafe(32)) for _ in range(6)]

    def compete(pair):
        try:
            return db.activate(code, *pair, token, cert)
        except HTTPException as exc:
            assert exc.status_code == 401
            return None

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(compete, proof))
    (winner,) = [item for item in results if item]
    claim, tunnel = proof[results.index(winner)]
    assert not {"control_token", "tunnel_token"} & winner.keys()
    assert db.status(files[0].stem) == "activated"
    assert db.binding(claim, "GET")["url"] is None
    assert not db.permit("Login", {"user": winner["device_id"], "metas": {"device_token": tunnel}})
    reopened = main.Registry(db.path, DOMAIN, SERVER)
    assert reopened.activate(code, claim, tunnel, token, cert) == winner
    assert not compete((claim, secrets.token_urlsafe(32)))
    assert not compete((secrets.token_urlsafe(32), tunnel))
    db.binding(claim, "PUT", "my-home")
    assert db.status(files[0].stem) == "bound"
    db.revoke(files[0].stem)
    db.revoke(files[1].stem)
    assert not compete((claim, tunnel))
    assert db.status(files[0].stem) == db.status(files[1].stem) == "revoked"
    with pytest.raises(HTTPException):
        db.activate(second, *proof[0], token, cert)
    assert db.status(files[2].stem) == "pending"


@pytest.mark.parametrize("factory", [True, False])
def test_activation_survives_lost_reply(db, cert, tmp_path, monkeypatch, factory):
    from app import remote_activation as activation

    directory = tmp_path / "remote"
    monkeypatch.setenv("SMART_HOME_PROVISION_URL", db.control)
    db.codes("factory" if factory else "self", 1, tmp_path / "out", "test-box")
    code = (tmp_path / "out/test-box.txt").read_text()
    with pytest.raises(ValueError):
        activation.stage(directory, code, factory=not factory)
    activation.stage(directory, code.lower(), factory=factory)
    with pytest.raises(FileExistsError):
        activation.stage(directory, code, factory=factory)
    pending = directory / "activation.json"
    assert "control_token" not in pending.read_text()
    assert pending.stat().st_mode & 0o777 == 0o600
    monkeypatch.setenv("SMART_HOME_PROVISION_URL", "https://provision.others.example.net")
    assert activation.state(directory) == "activation_config_error"
    assert activation.tick(directory) == 2
    monkeypatch.setenv("SMART_HOME_PROVISION_URL", db.control)
    if factory:
        activation.consent(directory)
    sent = []
    client = httpx2.Client
    with TestClient(main.create_app(db, (secrets.token_hex(32), cert))) as api:
        def handler(request):
            assert request.url == db.control + "/v1/devices/activate"
            assert request.headers["authorization"] == "Bearer " + code.strip().replace("-", "")
            sent.append(request.content)
            response = api.post(request.url.path, json=json.loads(request.content),
                                headers={"Authorization": request.headers["authorization"]})
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            if len(sent) == 1:
                raise httpx2.ReadTimeout("lost reply")
            return httpx2.Response(200, json=response.json())

        monkeypatch.setattr(activation.httpx2, "Client", lambda **kwargs: client(
            **kwargs, transport=httpx2.MockTransport(handler)))
        assert activation.tick(directory) <= 3
        assert activation.state(directory) == "activation_waiting"
        assert not (directory / "access.json").exists()
        record = json.loads(pending.read_text())
        record["next"] = 0
        activation.persist(pending, record)
        activation.tick(directory)
        assert sent[0] == sent[1] and len(sent) == 2
        assert not pending.exists()
        cfg = RemoteConfig.load(directory)
        assert isinstance(cfg, FrpConfig) and cfg.bound_prefix(directory) is None
        assert code.strip().replace("-", "") not in (directory / "access.json").read_text()
        with pytest.raises(FileExistsError):
            activation.stage(directory, code, factory=factory)
        activation.persist(pending, record)
        activation.tick(directory)
        assert not pending.exists() and len(sent) == 2


def test_activation_rejection_throttle_and_retry(db, cert, tmp_path, monkeypatch):
    from app import remote_activation as activation

    with TestClient(main.create_app(db, (secrets.token_hex(32), cert))) as api:
        for i in range(16):
            reply = api.post("/v1/devices/activate", json={"control_token": "c" * 43, "tunnel_token": "t" * 43},
                             headers={"Authorization": "Bearer S" + "A" * 26})
            assert reply.status_code == (401 if i < 15 else 429)
            assert "c" * 43 not in reply.text
    monkeypatch.setenv("SMART_HOME_PROVISION_URL", db.control)
    monkeypatch.setattr(activation, "exchange", lambda pending: None)
    for factory in (True, False):
        directory = tmp_path / str(factory)
        code = ("F" if factory else "S") + "A" * 26
        activation.stage(directory, code, factory=factory)
        if factory:
            activation.consent(directory)
        activation.tick(directory)
        assert code not in (directory / "activation.json").read_text()
        assert activation.state(directory) == ("factory_failed" if factory else "activation_failed")
        if factory:
            with pytest.raises(FileExistsError):
                activation.stage(directory, "S" + "B" * 26, factory=False)
        else:
            activation.stage(directory, "S" + "B" * 26, factory=False)
