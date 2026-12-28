"""Offline local login, owner isolation and recovery against simulated providers."""
import asyncio
import json
import logging

import httpx2
import pytest
from fastapi import HTTPException

from app import quark_local as local

START = {"status": 2000000, "data": {"members": {"token": "private-challenge"}}}
CONFIRMED = {"status": 2000000, "data": {"members": {"service_ticket": "private-ticket"}}}
DIRECTORY = {"code": 0, "data": {"list": []}}
UID = "user-test-only"
SECRET = "private-session"
HIDDEN = (UID, SECRET, "private-ticket", "private-challenge", "private-updated", "__pus")


def session(uid=UID, value=SECRET):
    return httpx2.Response(200, json={"data": {}}, headers=[
        ("Set-Cookie", f"__uid={uid}; Domain=.quark.cn; Secure; Path=/"),
        ("Set-Cookie", f"__pus={value}; Domain=.quark.cn; Secure; HttpOnly; Path=/"),
        ("Set-Cookie", "foreign=ignored; Domain=foreign.example; Path=/"),
    ])


@pytest.fixture
def provider(monkeypatch):
    pending, calls = [], []

    async def respond(self, request):
        assert request.url.scheme == "https"
        assert request.url.host in {"pan.quark.cn", "uop.quark.cn", "drive.quark.cn"}
        assert ("cookie" in request.headers) == (request.url.host == "drive.quark.cn")
        calls.append(request)
        value = pending.pop(0)
        if isinstance(value, Exception):
            raise value
        return value if isinstance(value, httpx2.Response) else httpx2.Response(200, json=value)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", respond)

    def queue(*items):
        pending.extend(items)
        return calls
    return queue


def test_login_does_not_disclose_session(provider, caplog):
    caplog.set_level(logging.DEBUG)
    calls = provider(START, {"status": 50004001}, CONFIRMED, session(),
                     httpx2.Response(200, json=DIRECTORY, headers={
                         "Set-Cookie": "__puus=private-updated; Domain=quark.cn; Path=/; Secure"}))
    scan = asyncio.run(local.start())
    assert scan.image.startswith("data:image/png;base64,") and not scan.verification_uri
    assert asyncio.run(local.poll(scan)) == "waiting"
    result = asyncio.run(local.poll(scan))
    assert result == {"cookie": f"__uid={UID}; __pus={SECRET}; __puus=private-updated"}
    assert len(calls) == 5 and calls[-1].url.params["_size"] == "1"
    assert all(secret not in caplog.text + repr(scan) for secret in HIDDEN)
    with pytest.raises(HTTPException) as expired:
        asyncio.run(local.poll(scan))
    assert expired.value.status_code == 410


@pytest.mark.parametrize("replies,status", [
    ([{"status": 50004002}], 410), ([{"status": 50004004}], 410), ([{"status": 50004003}], 422),
    ([{"status": 2000000, "data": {}}], 502), ([{}], 422),
    ([httpx2.Response(302, headers={"Location": "https://attacker.invalid"})], 502),
    ([httpx2.Response(403)], 422), ([httpx2.Response(429)], 429),
    ([httpx2.Response(200, content=b"x" * 262145)], 502),
    ([httpx2.Response(200, content=b'{"status":1,"status":2000000}')], 502),
    ([httpx2.ReadTimeout(SECRET)], 502),
    ([CONFIRMED, {}], 502), ([CONFIRMED, session(value="")], 502),
    ([CONFIRMED, session(), {"code": 401, "message": SECRET}], 422),
    ([CONFIRMED, session(), {"code": False, "data": {"list": []}}], 422),
    ([CONFIRMED, session(), {"code": 0, "data": {}}], 422),
    ([CONFIRMED, session(), httpx2.Response(200, json=DIRECTORY, headers={
        "Set-Cookie": "__uid=another; Domain=.quark.cn; Path=/"})], 502),
])
def test_stop_on_invalid_or_denied_login(provider, replies, status):
    calls = provider(START, *replies)
    with pytest.raises(HTTPException) as failure:
        asyncio.run(local.poll(asyncio.run(local.start())))
    assert failure.value.status_code == status and len(calls) == len(replies) + 1
    assert all(value not in failure.value.detail for value in HIDDEN)


@pytest.mark.parametrize("cookie", [
    "__uid=a; __uid=b", "__uid=a; __UID=b", "__UID=a", "__uid=", "other=foo",
    "__uid=a; broken", "__uid=a; foo=one; foo=two", "__uid=a; foo=bad\\value", "__uid=a\n",
])
def test_refuse_ambiguous_login_cookies(cookie):
    with pytest.raises(HTTPException) as exc:
        local.cookie_fields(cookie)
    assert exc.value.status_code == 422
    assert "__uid" not in exc.value.detail
