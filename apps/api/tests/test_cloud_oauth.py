import asyncio
import base64
import hashlib
import logging
from urllib.parse import parse_qs

import httpx2
import pytest
from fastapi import HTTPException

from app import cloud_oauth as oauth

APP = "fixture-client"
SECRET = "fixture-secret"
ACCESS = "fixture-access"
REFRESH = "fixture-refresh"
PII = "private-upstream-detail"
BAIDU = {
    "device_code": "temporary-device-code", "user_code": "testCODE",
    "interval": 5, "expires_in": 300, "qrcode_url": "https://example.invalid/ignore",
}
DEVICE = {"uid": "fixture-id", "time": 1234567890, "sign": "signed-status",
          "qrcode": "https://115.com/scan/dg-fixture-id"}


@pytest.fixture
def mock(monkeypatch):
    client = httpx2.AsyncClient
    requests = []

    def install(*replies):
        queue = iter(replies)

        def handle(request):
            assert request.url.scheme == "https"
            assert all(value not in str(request.url) for value in (SECRET, ACCESS, REFRESH, BAIDU["device_code"]))
            requests.append(request)
            result = next(queue, None)
            if result is None:
                pytest.fail("Unexpected outbound request")
            if isinstance(result, Exception):
                raise result
            if isinstance(result, httpx2.Response):
                return result
            return httpx2.Response(200, json=result)

        def make(**kwargs):
            assert kwargs["follow_redirects"] is kwargs["trust_env"] is False
            assert kwargs["headers"]["Accept-Encoding"] == "identity"
            return client(transport=httpx2.MockTransport(handle), **kwargs)

        monkeypatch.setattr(httpx2, "AsyncClient", make)
        return requests

    return install


def _form(request):
    assert request.method == "POST" and not request.url.query
    return {key: value[0] for key, value in parse_qs(request.content.decode()).items()}


def _png(image: str):
    prefix, encoded = image.split(",", 1)
    assert prefix == "data:image/png;base64"
    assert base64.b64decode(encoded, validate=True).startswith(b"\x89PNG\r\n\x1a\n")


def _ok(data):
    return {"state": 1, "code": 0, "data": data}


def test_115_device_grant_exchanges_only_after_confirmation(mock, caplog):
    caplog.set_level(logging.INFO, logger="httpx2")
    calls = mock(_ok(DEVICE), _ok({"status": 0}), _ok({"status": 1}), _ok({"status": 2}),
                 _ok({"access_token": ACCESS, "refresh_token": REFRESH, "extra": PII}))
    challenge = asyncio.run(oauth.start("115", "12345", ""))
    _png(challenge.image)
    assert 0 < challenge.interval < challenge.expires_in <= 180
    assert calls[0].url == "https://passportapi.115.com/open/authDeviceCode"
    first = _form(calls[0])
    assert first["client_id"] == "12345" and first["code_challenge_method"] == "sha256"
    assert "code_verifier" not in first
    assert asyncio.run(oauth.poll(challenge)) == "waiting"
    assert asyncio.run(oauth.poll(challenge)) == "scanned"
    assert len(calls) == 3
    addition = asyncio.run(oauth.poll(challenge))
    assert addition == {"root_folder_id": "0", "access_token": ACCESS, "refresh_token": REFRESH,
                        "limit_rate": 1, "page_size": 200}
    for request in calls[1:4]:
        assert request.method == "GET"
        assert str(request.url).split("?")[0] == "https://qrcodeapi.115.com/get/status/"
        assert dict(request.url.params) == {k: str(DEVICE[k]) for k in ("uid", "time", "sign")}
    assert calls[4].url == "https://passportapi.115.com/open/deviceCodeToToken"
    last = _form(calls[4])
    verifier = last["code_verifier"]
    assert len(verifier) == 64 and last["uid"] == DEVICE["uid"]
    assert base64.b64encode(hashlib.sha256(verifier.encode()).digest()).decode() == first["code_challenge"]
    for value in (DEVICE["uid"], DEVICE["sign"], verifier, ACCESS, REFRESH, PII):
        assert value not in caplog.text and value not in repr(challenge)


def test_115_randomizes_each_verifier(mock):
    calls = mock(_ok(DEVICE), _ok(DEVICE))
    asyncio.run(oauth.start("115", "12345", ""))
    asyncio.run(oauth.start("115", "12345", ""))
    assert _form(calls[0])["code_challenge"] != _form(calls[1])["code_challenge"]


def test_115_status_timeout_waits_but_token_timeout_is_not_retried(mock):
    calls = mock(_ok(DEVICE), httpx2.ReadTimeout(PII), _ok({"status": 2}), httpx2.ReadTimeout(PII))
    challenge = asyncio.run(oauth.start("115", "12345", ""))
    assert asyncio.run(oauth.poll(challenge)) == "waiting"
    with pytest.raises(HTTPException) as error:
        asyncio.run(oauth.poll(challenge))
    assert error.value.status_code == 502 and PII not in error.value.detail
    assert len(calls) == 4


@pytest.mark.parametrize("reply", [
    {"data": {"status": 2}}, {"state": 0, "data": {"status": 2}},
    {"code": 1, "data": {"status": 2}}, {"errno": 1, "error": PII},
])
def test_115_rejected_or_incomplete_envelope_does_not_exchange(mock, reply):
    calls = mock(_ok(DEVICE), reply)
    challenge = asyncio.run(oauth.start("115", "12345", ""))
    with pytest.raises(HTTPException) as error:
        asyncio.run(oauth.poll(challenge))
    assert error.value.status_code in (410, 502) and PII not in error.value.detail
    assert len(calls) == 2


@pytest.mark.parametrize("status,expected", [(-1, 410), (-2, 410), ("2", 502), (True, 502), (99, 502)])
def test_115_never_exchanges_unknown_declined_or_expired_codes(status, expected, mock):
    calls = mock(_ok(DEVICE), _ok({"status": status}))
    challenge = asyncio.run(oauth.start("115", "12345", ""))
    with pytest.raises(HTTPException) as error:
        asyncio.run(oauth.poll(challenge))
    assert error.value.status_code == expected and len(calls) == 2


@pytest.mark.parametrize("changes", [
    {"qrcode": "https://115.com.example.invalid/scan/abc"},
    {"qrcode": "https://115.com/scan/abc?redirect=evil"},
    {"qrcode": "data:text/html,hello"}, {"sign": "bad\nvalue"}, {"uid": 3}, {"time": False},
])
def test_115_rejects_invalid_link_or_challenge(changes, mock):
    mock(_ok({**DEVICE, **changes}))
    with pytest.raises(HTTPException) as error:
        asyncio.run(oauth.start("115", "12345", ""))
    assert error.value.status_code == 502


def test_baidu_uses_local_qr_official_download_and_direct_refresh(mock, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="httpx2")
    calls = mock(BAIDU, httpx2.Response(400, json={"error": "authorization_pending"}),
                 {"error": "slow_down"}, {"scope": "basic netdisk", "access_token": ACCESS, "refresh_token": REFRESH})
    original = oauth._image
    texts = []

    def capture(text):
        texts.append(text)
        return original(text)

    monkeypatch.setattr(oauth, "_image", capture)
    challenge = asyncio.run(oauth.start("baidu", APP, SECRET))
    _png(challenge.image)
    assert challenge.user_code == BAIDU["user_code"] != challenge.code
    assert texts == ["https://openapi.baidu.com/device?code=testCODE&display=mobile"]
    assert challenge.interval == 5 and challenge.expires_in == 300
    assert len(calls) == 1 and calls[0].url == "https://openapi.baidu.com/oauth/2.0/device/code"
    assert _form(calls[0]) == {"client_id": APP, "response_type": "device_code", "scope": "basic,netdisk"}
    assert asyncio.run(oauth.poll(challenge)) == "waiting"
    assert asyncio.run(oauth.poll(challenge)) == "waiting"
    assert challenge.interval == 10
    storage = asyncio.run(oauth.poll(challenge))
    assert storage == {"root_folder_path": "/", "client_id": APP, "client_secret": SECRET,
                       "AccessToken": ACCESS, "refresh_token": REFRESH,
                       "download_api": "official", "use_online_api": False, "api_url_address": ""}
    for request in calls[1:]:
        assert request.url == "https://openapi.baidu.com/oauth/2.0/token"
        assert _form(request) == {"grant_type": "device_token", "client_id": APP, "client_secret": SECRET,
                                  "code": BAIDU["device_code"]}
    for value in (SECRET, ACCESS, REFRESH, BAIDU["device_code"], BAIDU["user_code"]):
        assert value not in caplog.text and value not in repr(challenge)


@pytest.mark.parametrize("reply,expected", [
    ({"error": "access_denied"}, 410), ({"error": "expired_token"}, 410), ({"error": "invalid_grant"}, 410),
    ({"error": "invalid_client", "error_description": PII}, 422),
    ({"access_token": ACCESS}, 502), ({"refresh_token": REFRESH}, 502),
    ({"access_token": ACCESS, "refresh_token": REFRESH, "scope": "basic"}, 422),
    ({"access_token": ACCESS, "refresh_token": "unsafe\nvalue"}, 502),
])
def test_baidu_poll_errors_never_expose_upstream_or_credentials(mock, reply, expected):
    mock(BAIDU, reply)
    challenge = asyncio.run(oauth.start("baidu", APP, SECRET))
    with pytest.raises(HTTPException) as error:
        asyncio.run(oauth.poll(challenge))
    assert error.value.status_code == expected
    assert all(v not in str(error.value.detail) for v in (PII, SECRET, ACCESS, REFRESH))


@pytest.mark.parametrize("drive,client,secret", [
    ("quark", APP, SECRET), ("115", "", ""), ("115", "letters", ""), ("115", "12345", SECRET),
    ("baidu", APP, ""), ("baidu", "bad\nvalue", SECRET), ("baidu", APP, "X" * 129),
])
def test_invalid_or_unsupported_application_never_contacts_a_provider(mock, drive, client, secret):
    calls = mock()
    with pytest.raises(HTTPException) as error:
        asyncio.run(oauth.start(drive, client, secret))
    assert error.value.status_code == 422 and not calls


@pytest.mark.parametrize("reply,expected", [
    (httpx2.Response(302, headers={"Location": "https://example.invalid/"}), 502),
    (httpx2.Response(401, text=PII), 422), (httpx2.Response(429, text=PII), 429),
    (httpx2.Response(200, content=b" " * 65537), 502), (httpx2.Response(200, text=PII), 502),
    (httpx2.ReadError(PII), 502), ([], 502), ({**BAIDU, "user_code": "foo&redirect=bar"}, 502),
    ({**BAIDU, "interval": True}, 502), ({**BAIDU, "expires_in": 0}, 502),
])
def test_reject_redirects_invalid_data_and_network_errors(mock, reply, expected):
    calls = mock(reply)
    with pytest.raises(HTTPException) as error:
        asyncio.run(oauth.start("baidu", APP, SECRET))
    assert error.value.status_code == expected and len(calls) == 1
    assert PII not in error.value.detail and SECRET not in error.value.detail
