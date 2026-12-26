"""Only synthetic configuration and mock RFC 8628 responses. No live endpoints."""
import asyncio
import base64
import json
import logging
from dataclasses import replace
from urllib.parse import parse_qs

import httpx2
import pytest
from fastapi import HTTPException

from app import quark_oauth as quark

ENV = "CINEMA_QUARK_CONFIG_FILE"
SETTINGS = {
    "device_endpoint": "https://issuer.test/oauth/device",
    "token_endpoint": "https://issuer.test/oauth/token",
    "verification_origin": "https://verification.test",
    "client_id": "private-app",
    "sign_key": "fixture-driver-sign-key",
    "scope": "storage.read offline_access",
}
PUBLIC = quark.Config(**SETTINGS)
PRIVATE = replace(PUBLIC, client_secret="example:A +%/b")
PAGE = "https://verification.test/confirm"
QR = PAGE + "?user_code=OTD-VVR"
DEVICE = {"user_code": "OTD-VVR", "device_code": "private-device-code",
          "verification_uri": PAGE, "verification_uri_complete": QR, "expires_in": 300}
GRANT = {"token_type": "Bearer", "access_token": "private-access", "refresh_token": "private-refresh",
         "scope": "offline_access storage.read", "expires_in": 7200}
DETAIL = "sensitive-provider-message"
HIDDEN = [PRIVATE.client_secret, PUBLIC.sign_key, DEVICE["device_code"], GRANT["access_token"],
          GRANT["refresh_token"], DETAIL]


@pytest.fixture(autouse=True)
def mock(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    client = httpx2.AsyncClient
    calls = []
    replies = []

    def handle(request):
        assert request.method == "POST"
        assert str(request.url) in (PUBLIC.device_endpoint, PUBLIC.token_endpoint)
        assert request.headers["Accept-Encoding"] == "identity"
        assert request.headers["Content-Type"] == "application/x-www-form-urlencoded"
        assert PUBLIC.sign_key not in request.content.decode() + repr(request.headers)
        calls.append(request)
        assert replies, "unexpected OAuth request"
        result = replies.pop(0)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, httpx2.Response):
            return result
        return httpx2.Response(200, json=result)

    def create(**kwargs):
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        return client(transport=httpx2.MockTransport(handle), **kwargs)

    def queue(*items):
        replies.extend(items)
        return calls

    monkeypatch.setattr(httpx2, "AsyncClient", create)
    return queue


def _form(request):
    return {key: values[0] for key, values in parse_qs(request.content.decode()).items()}


def _fails(coroutine, code):
    with pytest.raises(HTTPException) as failure:
        asyncio.run(coroutine)
    assert failure.value.status_code == code
    assert all(value not in failure.value.detail for value in HIDDEN)


def test_disabled_by_default_loads_only_private_file(tmp_path, monkeypatch):
    assert quark.load() is None
    path = tmp_path / "private.json"
    monkeypatch.setenv(ENV, str(path))
    assert quark.load() is None
    for value in (b"[]", b"not-json", b"\xff", b'{"a":NaN}', b" " * 16384 + json.dumps(SETTINGS).encode(),
                  b'{"client_id":"other",' + json.dumps(SETTINGS).encode()[1:]):
        path.write_bytes(value)
        assert quark.load() is None
    for key in SETTINGS:
        path.write_text(json.dumps({k: v for k, v in SETTINGS.items() if k != key}))
        assert quark.load() is None
    path.write_text(json.dumps(SETTINGS))
    assert quark.load() == PUBLIC
    path.write_text(json.dumps({**SETTINGS, "client_secret": PRIVATE.client_secret}))
    assert quark.load() == PRIVATE
    assert all(value not in repr(quark.load()) for value in HIDDEN)


@pytest.mark.parametrize("changes", [
    {"client_id": "bad&key"}, {"client_id": 5}, {"sign_key": "a" * 129}, {"client_secret": "bad\nvalue"},
    {"client_secret": None}, {"scope": ""}, {"scope": "a\nb"}, {"scope": ["read"]}, {"other": "unsupported"},
    {"device_endpoint": "http://issuer.test/device"}, {"token_endpoint": "https://other.test/token"},
    {"device_endpoint": "https://issuer.test/../device"}, {"token_endpoint": "https://issuer.test/%2e%2e/t"},
    {"token_endpoint": "https://issuer.test/token?token=example"}, {"token_endpoint": "https://issuer.test/t#f"},
    {"device_endpoint": "https://user:password@issuer.test/device"}, {"verification_origin": "https://127.0.0.1"},
    {"verification_origin": "https://[::1]"}, {"verification_origin": "https://localhost"},
    {"verification_origin": "https://host.local"}, {"verification_origin": "https://example.test:8443"},
    {"verification_origin": "https://example.test/path"}, {"verification_origin": "https://v.test?x=1"},
])
def test_invalid_configs_are_disabled(tmp_path, monkeypatch, changes):
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps({**SETTINGS, **changes}))
    monkeypatch.setenv(ENV, str(path))
    assert quark.load() is None


@pytest.mark.parametrize("config", [PUBLIC, PRIVATE])
def test_device_flow_and_token_renewal(config, mock, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="httpx2")
    rendered = []
    image = quark.oauth._image

    def capture(value):
        rendered.append(value)
        return image(value)

    monkeypatch.setattr(quark.oauth, "_image", capture)
    calls = mock(DEVICE, httpx2.Response(400, json={"error": "authorization_pending"}),
                 {"error": "slow_down"}, httpx2.ConnectTimeout(DETAIL), GRANT,
                 {"access_token": "second-access", "token_type": "bearer"},
                 {"access_token": "third-access", "token_type": "Bearer", "refresh_token": "next-refresh"})
    challenge = asyncio.run(quark.start(config))
    assert challenge.drive == "quark" and challenge.code == DEVICE["device_code"]
    assert challenge.verification_uri == PAGE and challenge.user_code == DEVICE["user_code"]
    assert challenge.interval == 5 and challenge.expires_in == 300
    assert rendered == [QR] and challenge.image.startswith("data:image/png;base64,")
    for gap in (5, 10, 20):
        assert asyncio.run(quark.poll(config, challenge)) == "waiting"
        assert challenge.interval == gap
    tokens = asyncio.run(quark.poll(config, challenge))
    assert tokens == {"access_token": "private-access", "refresh_token": "private-refresh"}
    assert asyncio.run(quark.refresh(config, tokens["refresh_token"])) == {
        "access_token": "second-access", "refresh_token": "private-refresh",
    }
    assert asyncio.run(quark.refresh(config, tokens["refresh_token"])) == {
        "access_token": "third-access", "refresh_token": "next-refresh",
    }
    assert len(calls) == 7
    extra = {} if config.client_secret else {"client_id": PUBLIC.client_id}
    assert calls[0].url == config.device_endpoint
    assert _form(calls[0]) == {"scope": PUBLIC.scope, **extra}
    for request in calls[1:]:
        assert request.url == config.token_endpoint
    for request in calls[1:5]:
        assert _form(request) == {"grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                                  "device_code": DEVICE["device_code"], **extra}
    for request in calls[5:]:
        assert _form(request) == {"grant_type": "refresh_token", "refresh_token": "private-refresh", **extra}
    for request in calls:
        if config.client_secret:
            scheme, encoded = request.headers["Authorization"].split()
            assert scheme == "Basic"
            assert base64.b64decode(encoded) == b"private-app:example%3AA+%2B%25%2Fb"
        else:
            assert "Authorization" not in request.headers
    assert all(value not in caplog.text + repr(challenge) for value in [*HIDDEN, DEVICE["user_code"]])


def test_manual_verification_and_application_binding(mock, monkeypatch):
    challenge_data = {**DEVICE, "expires_in": 3600}
    del challenge_data["verification_uri_complete"]
    calls = mock(challenge_data)
    rendered = []
    monkeypatch.setattr(quark.oauth, "_image", rendered.append)
    challenge = asyncio.run(quark.start(PUBLIC))
    assert rendered == [PAGE] and challenge.expires_in == 600
    for wrong in (PRIVATE, replace(PUBLIC, scope="different"), replace(PUBLIC, token_endpoint="https://issuer.test/v2")):
        _fails(quark.poll(wrong, challenge), 410)
    _fails(quark.poll(PUBLIC, replace(challenge, drive="baidu")), 410)
    _fails(quark.refresh(PUBLIC, "bad\nrefresh"), 410)
    assert len(calls) == 1


@pytest.mark.parametrize("changes", [
    {"verification_uri": PAGE + "?secret=x"}, {"verification_uri": "https://other.test/confirm"},
    {"verification_uri": None}, {"verification_uri_complete": None},
    {"verification_uri_complete": "http://verification.test/code"},
    {"verification_uri_complete": "https://verification.test.evil.test/confirm"},
    {"verification_uri_complete": "https://verification.test@evil.test/confirm"},
    {"verification_uri_complete": "https://evil.test\\@verification.test/confirm"},
    {"verification_uri_complete": QR + "&next=https%3A%2F%2Fevil.test"},
    {"verification_uri_complete": QR + "&user_code=other"}, {"verification_uri_complete": QR + "#fragment"},
    {"verification_uri_complete": PAGE + "?user_code=another-code"},
    {"verification_uri_complete": QR + "&x=" + DEVICE["device_code"]},
    {"verification_uri_complete": PAGE + "?" + DEVICE["device_code"] + "=private"},
    {"user_code": DEVICE["device_code"]}, {"user_code": "a&b"}, {"device_code": "unsafe\ncode"},
    {"expires_in": 0}, {"interval": True}, {"interval": "5"},
])
def test_invalid_challenge_never_reaches_qr_encoder(mock, monkeypatch, changes):
    mock({**DEVICE, **changes})
    monkeypatch.setattr(quark.oauth, "_image", lambda value: pytest.fail("untrusted QR data"))
    _fails(quark.start(PUBLIC), 502)


@pytest.mark.parametrize("reply,code", [
    (httpx2.Response(302, headers={"Location": "https://other.test/"}), 502),
    (httpx2.Response(429, text=DETAIL), 429), (httpx2.Response(401, text=DETAIL), 422),
    (httpx2.Response(500, text=DETAIL), 502), (httpx2.Response(400, json=DEVICE), 502),
    (httpx2.Response(200, text=json.dumps(DEVICE)), 502),
    (httpx2.Response(200, content=b'{"device_code":"one",' + json.dumps(DEVICE).encode()[1:],
                     headers={"Content-Type": "application/json"}), 502),
    ({**DEVICE, "padding": "a" * 65536}, 502), ([], 502), (httpx2.ReadTimeout(DETAIL), 502),
    ({"error": "invalid_client", "error_description": DETAIL}, 422),
    ({**DEVICE, "interval": 300}, 410),
])
def test_upstream_failures_never_redirect_or_leak(mock, reply, code):
    calls = mock(reply)
    _fails(quark.start(PRIVATE), code)
    assert len(calls) == 1


@pytest.mark.parametrize("reply,code", [
    ({"error": "access_denied"}, 410), ({"error": "expired_token"}, 410),
    ({"error": "invalid_grant", "error_description": DETAIL}, 410), ({"error": "invalid_scope"}, 422),
    ({"error": "server_error"}, 502), ({**GRANT, "scope": "storage.read"}, 422),
    ({**GRANT, "scope": PUBLIC.scope + " storage.write"}, 422), ({**GRANT, "scope": None}, 422),
    ({**GRANT, "refresh_token": None}, 502), ({**GRANT, "access_token": "unsafe\nvalue"}, 502),
    ({**GRANT, "token_type": "MAC"}, 502), ({**GRANT, "expires_in": True}, 502),
    ({**GRANT, "access_token": PUBLIC.sign_key}, 502),
])
def test_reject_unsafe_grants_on_issue_and_refresh(mock, reply, code):
    calls = mock(DEVICE, reply, reply)
    challenge = asyncio.run(quark.start(PUBLIC))
    _fails(quark.poll(PUBLIC, challenge), code)
    _fails(quark.refresh(PUBLIC, "previous-refresh"), code)
    assert len(calls) == 3


@pytest.mark.parametrize("reply", [
    {"access_token": "a", "token_type": "Bearer"},
    {"access_token": "a", "refresh_token": "b"},
    {**GRANT, "access_token": DEVICE["device_code"]},
    {**GRANT, "refresh_token": DEVICE["device_code"]},
])
def test_initial_grant_requires_bearer_and_fresh_credential_pair(mock, reply):
    mock(DEVICE, reply)
    challenge = asyncio.run(quark.start(PRIVATE))
    _fails(quark.poll(PRIVATE, challenge), 502)
