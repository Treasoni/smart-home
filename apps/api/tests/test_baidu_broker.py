"""Exercise the separate publisher process with an entirely in-memory Baidu."""
import asyncio
import io
import logging
import re
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx2
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import baidu_broker as broker

ROOT = "/v1/baidu/"
KEY = "fixture-application"
SECRET = "fixture-application-secret"
PROOF = secrets.token_urlsafe(32)
OTHER = secrets.token_urlsafe(32)
PRIVATE = "private-baidu-response"
DEVICE = {"user_code": "ScanCode", "device_code": "fixture-device", "interval": 5, "expires_in": 300}
TOKENS = {"access_token": "fixture-access", "refresh_token": "fixture-refresh", "scope": "basic netdisk"}
RENEWED = {"access_token": "next-access", "refresh_token": "next-refresh", "scope": "basic,netdisk"}


@pytest.fixture(autouse=True)
def demo(monkeypatch):
    env = {"BAIDU_CLIENT_ID": KEY, "BAIDU_CLIENT_SECRET": SECRET,
           "BAIDU_GRANT_KEY": Fernet.generate_key().decode()}
    for name, value in env.items():
        monkeypatch.delenv(name + "_FILE", raising=False)
        monkeypatch.setenv(name, value)
    state = SimpleNamespace(env=env, calls=[], replies=[], now=1000)
    monkeypatch.setattr(broker, "monotonic", lambda: state.now)
    client = httpx2.AsyncClient

    async def baidu(request):
        assert request.method == "POST"
        assert str(request.url) in ("https://openapi.baidu.com/oauth/2.0/device/code",
                                    "https://openapi.baidu.com/oauth/2.0/token")
        state.calls.append({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        assert state.replies, "unexpected provider request"
        reply = state.replies.pop(0)
        if callable(reply):
            reply = await reply()
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx2.Response):
            return reply
        return httpx2.Response(200, json=reply)

    def mock(**kwargs):
        assert kwargs["trust_env"] is kwargs["follow_redirects"] is False
        return client(transport=httpx2.MockTransport(baidu), **kwargs)

    monkeypatch.setattr(httpx2, "AsyncClient", mock)
    return state


@pytest.fixture
def client():
    with TestClient(broker.app) as client:
        yield client


def _check(response, code):
    assert response.status_code == code
    assert response.headers["cache-control"] == "private, no-store"
    assert all(v not in response.text for v in (
        KEY, SECRET, PROOF, OTHER, PRIVATE, DEVICE["device_code"], TOKENS["refresh_token"], RENEWED["refresh_token"],
    ))
    if code != 200:
        assert set(response.json()) == {"detail"}
    return response.json()


def _send(client, action, code=200, proof=PROOF, **fields):
    return _check(client.post(ROOT + action, json={"proof": proof, **fields}), code)


def _start(client, demo, proof=PROOF):
    demo.replies.append(DEVICE)
    value = _send(client, "start", proof=proof)
    sid = value.pop("id")
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", sid) and sid != proof
    assert value == {"user_code": "ScanCode", "interval": 5, "expires_in": 300}
    return sid


def _ready(client, demo):
    sid = _start(client, demo)
    demo.now += 5
    demo.replies.append(TOKENS)
    result = _send(client, "poll", id=sid)
    grant = result.pop("grant")
    assert result == {"access_token": TOKENS["access_token"], "status": "ready"}
    assert 96 <= len(grant) <= 12288
    _send(client, "poll", 410, id=sid)
    return grant


@pytest.mark.parametrize("name,value", [
    ("BAIDU_CLIENT_ID", ""), ("BAIDU_CLIENT_SECRET", ""), ("BAIDU_GRANT_KEY", ""),
    ("BAIDU_GRANT_KEY", "not-a-key"), ("BAIDU_CLIENT_SECRET", "bad\nvalue"),
    ("BAIDU_CLIENT_ID_FILE", "ambiguous"),
])
def test_bad_config_fails_closed(monkeypatch, name, value, demo):
    monkeypatch.setenv(name, value)
    with TestClient(broker.app) as client:
        _check(client.get("/health"), 503)
        _send(client, "start", 503)
    assert not demo.calls


def test_secret_files_only_and_no_docs(monkeypatch, demo):
    for name in demo.env:
        monkeypatch.delenv(name)
        monkeypatch.setenv(name + "_FILE", name)
    monkeypatch.setattr(broker, "open", lambda path, mode: io.BytesIO((demo.env[path] + "\n").encode()),
                        raising=False)
    with TestClient(broker.app) as client:
        assert _check(client.get("/health"), 200) == {"status": "ok"}
        assert client.get("/openapi.json").status_code == client.get("/docs").status_code == 404
        _ready(client, demo)


def test_device_grant_is_single_use_and_bound_to_proof_and_app(demo, caplog, monkeypatch):
    caplog.set_level(logging.INFO)
    with TestClient(broker.app) as client:
        grant = _ready(client, demo)
        assert demo.calls == [
            {"client_id": KEY, "response_type": "device_code", "scope": "basic,netdisk"},
            {"grant_type": "device_token", "code": DEVICE["device_code"], "client_id": KEY, "client_secret": SECRET},
        ]
        _send(client, "refresh", 410, grant=grant, proof=OTHER)
        _send(client, "refresh", 410, grant=grant[:60] + "A_" + grant[60:])
        _send(client, "refresh", 410, grant=TOKENS["refresh_token"])
        assert len(demo.calls) == 2
    monkeypatch.setenv("BAIDU_CLIENT_ID", "another-app")
    with TestClient(broker.app) as client:
        _send(client, "refresh", 410, grant=grant)
        assert len(demo.calls) == 2
    monkeypatch.setenv("BAIDU_CLIENT_ID", KEY)
    with TestClient(broker.app) as client:
        demo.replies.append(RENEWED)
        answer = _send(client, "refresh", grant=grant)
        fresh = answer.pop("grant")
        assert fresh != grant and answer == {"access_token": RENEWED["access_token"]}
        assert demo.calls[-1] == {"grant_type": "refresh_token", "client_id": KEY,
                                  "client_secret": SECRET, "refresh_token": TOKENS["refresh_token"]}
        _send(client, "refresh", 410, grant=grant)
        demo.replies.append({"error": "expired_token", "error_description": PRIVATE})
        _send(client, "refresh", 410, grant=fresh)
        assert demo.calls[-1]["refresh_token"] == RENEWED["refresh_token"]
    for value in (PROOF, OTHER, KEY, SECRET, DEVICE["device_code"], DEVICE["user_code"], PRIVATE, grant, fresh,
                  TOKENS["access_token"], TOKENS["refresh_token"], RENEWED["access_token"], RENEWED["refresh_token"]):
        assert value not in caplog.text


def test_wrong_household_cannot_cancel_or_poll_and_slow_down_honored(client, demo):
    sid = _start(client, demo)
    other = _start(client, demo, OTHER)
    assert other != sid
    _send(client, "cancel", 410, id=sid, proof=OTHER)
    _send(client, "poll", 410, id=other)
    assert _send(client, "poll", id=sid) == {"status": "waiting", "interval": 5}
    assert len(demo.calls) == 2
    demo.replies.extend([{"error": "authorization_pending"}, {"error": "slow_down"}])
    demo.now += 5
    assert _send(client, "poll", id=sid) == {"status": "waiting", "interval": 5}
    demo.now += 5
    assert _send(client, "poll", id=sid) == {"status": "waiting", "interval": 10}
    demo.now += 6
    assert _send(client, "poll", id=sid) == {"status": "waiting", "interval": 10}
    assert _send(client, "cancel", id=sid) == {"status": "cancelled"}
    _send(client, "poll", 410, id=sid)
    demo.now += 300
    _send(client, "poll", 410, id=other, proof=OTHER)
    assert len(demo.calls) == 4


def test_replacement_grant_is_distinct_even_if_provider_token_did_not_change(client, demo):
    grant = _ready(client, demo)
    demo.replies.extend([TOKENS, RENEWED])
    fresh = _send(client, "refresh", grant=grant)["grant"]
    assert fresh != grant
    _send(client, "refresh", 410, grant=grant)
    assert _send(client, "refresh", grant=fresh)["access_token"] == RENEWED["access_token"]
    assert len(demo.calls) == 4


@pytest.mark.parametrize("reply,code", [
    ({"error": "access_denied", "error_description": PRIVATE}, 410),
    ({**TOKENS, "scope": "basic"}, 422),
    ({**TOKENS, "access_token": DEVICE["device_code"]}, 502),
])
def test_declined_invalid_or_unsafe_exchange_cannot_be_redeemed_again(client, demo, reply, code):
    sid = _start(client, demo)
    demo.now += 5
    demo.replies.append(reply)
    _send(client, "poll", code, id=sid)
    _send(client, "poll", 410, id=sid)
    assert len(demo.calls) == 2


@pytest.mark.parametrize("action", ["cancel", "expire", "refresh"])
def test_only_one_upstream_exchange_and_cancel_wins(client, demo, action):
    started, release = threading.Event(), threading.Event()

    async def delayed():
        started.set()
        assert await asyncio.to_thread(release.wait, 5)
        return RENEWED

    if action == "refresh":
        pending = {"action": "refresh", "grant": _ready(client, demo)}
    else:
        pending = {"action": "poll", "id": _start(client, demo)}
        demo.now += 5
    demo.replies.append(delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(_send, client, code=200 if action == "refresh" else 410, **pending)
        try:
            assert started.wait(5)
            if action == "refresh":
                _send(client, code=429, **pending)
            else:
                assert _send(client, **pending)["status"] == "waiting"
                if action == "cancel":
                    _send(client, "cancel", id=pending["id"])
                else:
                    demo.now += 300
        finally:
            release.set()
        result.result(timeout=5)
    assert len(demo.calls) == (3 if action == "refresh" else 2)


@pytest.mark.parametrize("response,code", [
    ({"error": "invalid_grant", "error_description": PRIVATE}, 410),
    ({"error": "invalid_client", "error_description": PRIVATE}, 422),
    ({"error": "slow_down", "error_description": PRIVATE}, 429),
    ({**RENEWED, "scope": "basic"}, 422), ({**RENEWED, "refresh_token": None}, 502),
    ({**RENEWED, "access_token": "bad\nvalue"}, 502), ({**RENEWED, "access_token": SECRET}, 502),
    (httpx2.ReadTimeout(PRIVATE), 502), (httpx2.Response(429, text=PRIVATE), 429),
    (httpx2.Response(302, headers={"Location": "https://example.invalid/"}), 502),
])
def test_refresh_errors_are_safe(client, demo, response, code):
    grant = _ready(client, demo)
    demo.replies.append(response)
    _send(client, "refresh", code, grant=grant)
    assert len(demo.calls) == 3


def test_no_extra_fields_embedded_secrets_or_large_bodies(client, demo):
    _send(client, "start", 422, proof=PROOF[:-1])
    _send(client, "start", 422, secret=SECRET)
    _send(client, "poll", 422, id=[])
    _send(client, "refresh", 422, grant=123)
    _send(client, "start?extra=1", 422)
    url = ROOT + "start"
    _check(client.post(url, content=PROOF), 415)
    for data, code in [
        (b'{"proof":', 422), (b'{"proof":"bad","proof":"' + PROOF.encode() + b'"}', 422),
        (b" " * 16385, 413), (iter([b" " * 8192, b" " * 8193]), 413),
    ]:
        _check(client.post(url, content=data, headers={"Content-Type": "application/json"}), code)
    assert not demo.calls


def test_rate_limit_ignores_caller_supplied_forwarding_headers_then_recovers(client, demo):
    for _ in range(10):
        _start(client, demo)
    _check(client.post(ROOT + "start", json={"proof": OTHER}, headers={"X-Forwarded-For": "192.0.2.2"}), 429)
    demo.now += 61
    _start(client, demo)
    assert len(demo.calls) == 11
