import json
import os
import runpy
import secrets
import time
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization

from app.lan_authority import mobile_state
from app.mobile_access import qr_code

URL = "/api/mobile-access"
ORIGIN = {"Origin": "http://127.0.0.1"}
IP = "192.168.30.5"


def publish(directory, state="ready", ip=IP, updated=None, **fields):
    data = {"state": state, "ip": ip, **fields}
    path = directory / "status.json"
    path.write_text(json.dumps(data))
    if updated is not None:
        os.utime(path, (updated, updated))


def headers(ip=IP):
    return {"Host": ip + ":8443", "X-Forwarded-Proto": "https"}


@pytest.fixture
def mobile(tmp_path, monkeypatch):
    home = tmp_path / "home"
    tool = runpy.run_path(str(Path(__file__).resolve().parents[3] / "deploy/lan_cert.py"))
    tool["issue"](home, IP)
    path = home / "mobile"
    path.mkdir()
    (path / "ca.crt").write_bytes((home / "ca.crt").read_bytes())
    monkeypatch.setenv("SMART_HOME_MOBILE_DIR", str(path))
    publish(path)
    return path


def test_local_card_contains_only_the_canonical_url_and_public_ca(mobile, browser, owner):
    with browser() as local:
        card = local.get(URL)
        assert card.headers["cache-control"] == "no-store"
        data = card.json()
        assert data["url"] == "https://" + IP + ":8443/"
        assert data["qr"] == qr_code(data["url"])
        assert data["qr"].startswith("data:image/png;base64,iVBOR")
        assert data["download"] and data["mode"] == "mac"
        pem = (mobile / "ca.crt").read_bytes()
        ca = x509.load_pem_x509_certificate(pem)
        assert data["fingerprint"] == ca.fingerprint(hashes.SHA256()).hex(":").upper()
        for ext, expected in [("crt", pem), ("cer", ca.public_bytes(serialization.Encoding.DER))]:
            result = local.get(URL + "/ca." + ext)
            assert result.status_code == 200 and result.content == expected
            assert result.headers["content-disposition"].endswith('Smart-Home-CA.' + ext + '"')
            assert result.headers["x-content-type-options"] == "nosniff"
        assert local.get(URL + "/ca.key").status_code == 422
        assert local.post("/api/auth/setup", json=owner).status_code == 201
        assert local.get(URL).json() == data
        publish(mobile, ip="192.168.30.7")
        moved = local.get(URL).json()
        assert moved["url"] == "https://192.168.30.7:8443/" and moved["qr"] != data["qr"]
        assert moved["fingerprint"] == data["fingerprint"]
        assert local.get("/api/auth/session").json()["user"]["role"] == "admin"


@pytest.mark.parametrize("bad", [
    {"ip": "127.0.0.1"}, {"ip": "8.8.8.8"}, {"ip": "198.18.0.4"}, {"ip": "192.168.01.2"},
    {"ip": "192.168.1.2:80/"}, {"ip": "10.2.3.4@invalid.test"}, {"ip": None},
    {"updated": 0}, {"updated": time.time()-16}, {"updated": time.time()+10000},
    {"state": "confirm", "challenge": "1234"}, {"state": "unknown"},
])
def test_invalid_dynamic_state_never_advertises_a_link(mobile, browser, bad):
    publish(mobile, **bad)
    assert mobile_state(mobile).host is None
    with browser() as local:
        assert local.get(URL).json() == {"mode": "mac", "state": "stopped"}
        assert local.get("/api/health", headers=headers()).status_code == 400


def test_stale_or_incomplete_state_keeps_local_recovery(mobile, browser):
    with browser() as local:
        for raw in ["{", "[]", "null", None]:
            if raw is None:
                (mobile / "status.json").unlink()
            else:
                (mobile / "status.json").write_text(raw)
            assert local.get(URL).json()["state"] == "stopped"
            assert local.get("/api/health").status_code == 200
        for state in ["offline", "checking", "error"]:
            publish(mobile, state)
            assert local.get(URL).json() == {"mode": "mac", "state": state}
            assert local.get("/api/health", headers=headers()).status_code == (200 if state == "checking" else 400)
            assert local.get("/api/auth/session", headers=headers()).status_code == 400


@pytest.mark.parametrize("failure", ["bundle", "wrong-cert", "key", "symlink", "absent"])
def test_ca_download_refuses_unsafe_or_misconfigured_contents(mobile, browser, failure):
    path = mobile / "ca.crt"
    if failure == "bundle":
        path.write_bytes(path.read_bytes() + (mobile.parent / "ca.key").read_bytes())
    elif failure == "wrong-cert":
        path.write_bytes((mobile.parent / "server/tls.crt").read_bytes())
    elif failure == "key":
        path.write_bytes((mobile.parent / "ca.key").read_bytes())
    else:
        path.unlink()
        if failure == "symlink":
            path.symlink_to(mobile.parent / "ca.crt")
    with browser() as local:
        assert local.get(URL).json()["state"] == "error"
        for ext in ["cer", "crt"]:
            result = local.get(URL + "/ca." + ext)
            assert result.status_code == 404 and b"PRIVATE" not in result.content


def test_network_approval_is_local_current_and_authorized(mobile, browser, owner):
    token = secrets.token_hex(16)
    publish(mobile, "confirm", challenge=token)
    post = URL + "/approve"
    with browser() as local:
        assert local.get(URL).json() == {"mode": "mac", "state": "confirm", "candidate": IP}
        assert local.post(post, json={"challenge": token}, headers=ORIGIN).status_code == 401
        assert local.post("/api/auth/setup", json=owner).status_code == 201
        assert local.get(URL).json()["challenge"] == token
        assert local.post(post, json={"challenge": token}).status_code == 403
        assert local.post(post, json={"challenge": token}, headers={"Origin": "https://invalid"}).status_code == 403
        assert local.post(post, json={"challenge": token, "ip": IP}, headers=ORIGIN).status_code == 422
        assert local.post(post, json={"challenge": secrets.token_hex(16)}, headers=ORIGIN).status_code == 409
        assert local.get(URL + "/grant").json() == {"grant": None}
        assert local.post(post, json={"challenge": token}, headers=ORIGIN).status_code == 204
        assert local.get(URL + "/grant").json() == {"grant": token}
        new = secrets.token_hex(16)
        publish(mobile, "confirm", ip="10.0.1.8", challenge=new)
        assert local.get(URL + "/grant").json() == {"grant": None}
        assert local.post(post, json={"challenge": token}, headers=ORIGIN).status_code == 409
        member = {"username": "家人", "password": secrets.token_hex(16)}
        assert local.post("/api/users", json={**member, "role": "member"}).status_code == 201
        with browser() as other:
            assert other.post("/api/auth/login", json=member).status_code == 200
            assert "challenge" not in other.get(URL).json()
            assert other.post(post, json={"challenge": new}, headers=ORIGIN).status_code == 403


def test_host_origin_and_session_boundaries_survive_dhcp(mobile, browser, owner):
    with browser() as local, browser("https://" + IP + ":8443") as phone:
        assert local.post("/api/auth/setup", json=owner).status_code == 201
        h = {**headers(), "Origin": "https://" + IP + ":8443"}
        assert phone.get(URL, headers=h).status_code == 401
        for path in ["/ca.crt", "/ca.cer", "/grant"]:
            assert phone.get(URL + path, headers=h).status_code == 403
        assert phone.post(URL + "/approve", json={"challenge": secrets.token_hex(16)}, headers=h).status_code == 403
        assert phone.post("/api/auth/login", headers=h, json=owner).status_code == 200
        card = phone.get(URL, headers=h).json()
        assert card["url"] == local.get(URL).json()["url"] and not card["download"]
        assert phone.get(URL, headers={**h, "X-Forwarded-Proto": "http"}).status_code == 400
        assert phone.get(URL, headers={**h, "Forwarded": "host=localhost"}).status_code == 400
        assert phone.get(URL, headers={**h, "Host": "127.0.0.1:8080"}).status_code == 400
        assert phone.get(URL, headers={**h, "Host": IP}).status_code == 400
        token = phone.cookies.get("smart_home_session")
        publish(mobile, ip="172.22.3.9")
        assert phone.get(URL, headers=h).status_code == 400
        moved = {**headers("172.22.3.9"), "Cookie": "smart_home_session=" + token}
        assert phone.get(URL, headers=moved).status_code == 401
        assert local.get("/api/auth/session").json()["user"]


def test_local_only_and_fixed_modes_never_infer_authority_from_forwarded_headers(browser, monkeypatch):
    with browser() as local:
        assert local.get(URL, headers={"X-Forwarded-Host": "evil"}).json() == {"mode": "fixed", "state": "local"}
        assert local.get(URL + "/ca.crt").status_code == 404
    monkeypatch.setenv("SMART_HOME_LAN_IP", IP)
    monkeypatch.setenv("SMART_HOME_HTTPS_PORT", "443")
    with browser() as local:
        result = local.get(URL, headers={"X-Forwarded-Host": "evil"}).json()
        assert result["url"] == "https://" + IP + "/" and not result["download"]
