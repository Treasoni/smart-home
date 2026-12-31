from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPResponse
import json
import socket
from types import SimpleNamespace

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import pytest

from deploy.remote import control


DOMAIN = "homes.example.net"


def public_key():
    return Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH).decode()


@pytest.fixture
def registry(tmp_path):
    return control.Registry(tmp_path / "registry.sqlite", DOMAIN)


def test_second_install_cannot_claim_existing_or_retired_prefix(registry):
    token_a, gateway_a, port_a = registry.provision("home-a", public_key())
    token_b, gateway_b, port_b = registry.provision("home-b", public_key())
    assert (gateway_a, port_a) != (gateway_b, port_b)
    assert registry.binding(token_a, "GET") == {"domain": DOMAIN, "prefix": None, "url": None}
    assert registry.binding(token_a, "PUT", "family") == {
        "domain": DOMAIN, "prefix": "family", "url": f"https://family.{DOMAIN}/",
    }
    assert registry.binding(token_a, "PUT", "family") == registry.binding(token_a, "GET")
    for stage in ("bound", "retired"):
        with pytest.raises(control.RequestError) as exc:
            registry.binding(token_b, "PUT", "family")
        assert exc.value.status == 409
        if stage == "bound":
            assert registry.binding(token_a, "PUT", "new-family")["prefix"] == "new-family"
    with pytest.raises(control.RequestError) as exc:
        registry.route(f"family.{DOMAIN}")
    assert exc.value.status == 404
    restarted = control.Registry(registry.path, DOMAIN)
    assert restarted.route(f"new-family.{DOMAIN}") == {
        control.UPSTREAM_HEADER: f"127.0.0.1:{port_a}",
        control.TOKEN_HEADER: gateway_a,
    }
    with pytest.raises(ValueError, match="基域名"):
        control.Registry(registry.path, "other.example.net")
    assert registry.binding(token_a, "DELETE")["prefix"] is None
    with pytest.raises(control.RequestError) as exc:
        registry.route(f"new-family.{DOMAIN}")
    assert exc.value.status == 404


def test_simultaneous_claims_allocate_one_prefix_once(registry):
    first = registry.provision("home-a", public_key())[0]
    second = registry.provision("home-b", public_key())[0]

    def claim(token):
        try:
            return registry.binding(token, "PUT", "same")["prefix"]
        except control.RequestError as exc:
            return exc.status

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert set(workers.map(claim, [first, second])) == {"same", 409}


def test_ssh_keys_have_distinct_restricted_loopback_ports_and_revocation(registry):
    key = public_key()
    token, _, port = registry.provision("room", key + " device comment")
    assert registry.authorized_keys() == f'restrict,port-forwarding,permitlisten="127.0.0.1:{port}" {key}\n'
    with pytest.raises(ValueError, match="重复"):
        registry.provision("other", key)
    with pytest.raises(ValueError):
        registry.provision("other", "ssh-ed25519 YQ==")
    registry.binding(token, "PUT", "living")
    registry.revoke("room")
    assert registry.authorized_keys() == ""
    with pytest.raises(control.RequestError) as exc:
        registry.binding(token, "GET")
    assert exc.value.status == 401
    with pytest.raises(control.RequestError) as exc:
        registry.route(f"living.{DOMAIN}")
    assert exc.value.status == 404
    assert registry.provision("replacement", public_key())[2] != port


def http(registry, method, path, *, headers=None, body=b""):
    lines = [f"{method} {path} HTTP/1.0"]
    lines.extend(f"{key}: {value}" for key, value in (headers or {}).items())
    if body:
        lines.extend([f"Content-Length: {len(body)}", "Content-Type: application/json"])
    packet = ("\r\n".join(lines) + "\r\n\r\n").encode() + body
    caller, server = socket.socketpair()
    with caller, server:
        caller.settimeout(1)
        caller.sendall(packet)
        control.Handler(server, ("127.0.0.1", 0), SimpleNamespace(registry=registry))
        response = HTTPResponse(caller)
        response.begin()
        payload = response.read()
        return response.status, response.headers, json.loads(payload) if payload else None


def test_control_http_rejects_unknown_host_and_keeps_secrets_out_of_binding(registry):
    token, gateway, port = registry.provision("home-a", public_key())
    assert http(registry, "GET", "/v1/binding")[0] == 401
    auth = {"Authorization": f"Bearer {token}"}
    for prefix in ("-invalid", "www", "different.example.net", "Foo", "abc-"):
        assert http(registry, "PUT", "/v1/binding", headers=auth,
                    body=json.dumps({"prefix": prefix}).encode())[0] == 422
    status, headers, value = http(registry, "PUT", "/v1/binding", headers=auth, body=b'{"prefix":"my-home"}')
    assert status == 200 and headers["Cache-Control"] == "no-store" and control.TOKEN_HEADER not in headers
    assert value == {"domain": DOMAIN, "prefix": "my-home", "url": f"https://my-home.{DOMAIN}/"}
    for host in ("bad." + DOMAIN, f"my-home.{DOMAIN}.example.org", f"nested.my-home.{DOMAIN}"):
        assert http(registry, "GET", "/_route", headers={control.HOST_HEADER: host})[0] == 404
    status, headers, value = http(registry, "GET", "/_route", headers={control.HOST_HEADER: f"my-home.{DOMAIN}"})
    assert status == 204 and value is None
    assert headers[control.UPSTREAM_HEADER] == f"127.0.0.1:{port}"
    assert headers[control.TOKEN_HEADER] == gateway
