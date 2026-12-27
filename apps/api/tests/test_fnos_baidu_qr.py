"""Offline Baidu web QR and media folder contract. No browser, account or network."""
import asyncio
import json
import logging
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi import HTTPException

from app import fnos_baidu_qr as local, fnos_drive
from app.fnos_skill_types import Entry, SkillError

START = {"errno": 0, "sign": "test-challenge"}
WAIT = {"errno": 1}
CONFIRM = {"errno": 0, "channel_v": json.dumps({"status": 0, "v": "test-temporary"})}
TOKEN = {"errno": 0, "result": {"bdstoken": "test-csrf"}}
EMPTY = {"errno": 0, "list": []}
SESSION = {"cookie": "BDUSS=test-login"}
PRIVATE = ("test-challenge", "test-temporary", "test-login", "test-csrf", "test-device", "test-passport")
FOLDER = Entry("/家庭", "家庭", True, identity="9023456789123456789")
SOURCE = Entry("/待整理/蓝海 2025.mkv", "蓝海 2025.mkv", False, 315, "14")
NAME = "蓝海 (2025)"
LEAF = Entry(FOLDER.id + "/" + NAME, NAME, True, identity="754")


def as_row(item):
    return dict(path=item.id, server_filename=item.name, isdir=int(item.folder), size=item.size, fs_id=item.identity)


def directory(*items):
    return {"errno": 0, "list": [as_row(item) for item in items]}


def grant():
    return httpx2.Response(200, headers=[
        ("Set-Cookie", "BDUSS=test-login; Domain=.baidu.com; Path=/; HttpOnly; Secure"),
        ("Set-Cookie", "STOKEN=test-passport; Path=/; HttpOnly; Secure"),
        ("Set-Cookie", "ignored=test-other; Domain=.baidu.com; Path=/; Secure"),
    ])


@pytest.fixture
def server(monkeypatch):
    calls, replies = [], []

    def respond(req):
        assert req.url.scheme == "https" and req.url.host in ("passport.baidu.com", "pan.baidu.com")
        calls.append(req)
        answer = replies.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, httpx2.Response) else httpx2.Response(200, json=answer)

    monkeypatch.setattr(fnos_drive, "_client", lambda: httpx2.AsyncClient(
        transport=httpx2.MockTransport(respond), follow_redirects=False, trust_env=False))
    return calls, replies


def test_admin_must_approve_and_probe_is_read_only(server, monkeypatch, caplog):
    calls, replies = server
    caplog.set_level(logging.DEBUG)
    qr = []
    render = local.cloud_oauth._image

    def capture(url):
        qr.append(urlsplit(url))
        return render(url)

    monkeypatch.setattr(local.cloud_oauth, "_image", capture)
    replies.extend([
        httpx2.Response(200, text="{'errno':0,'sign':'test-challenge'}",
                        headers={"Set-Cookie": "BAIDUID=test-device; Path=/; Secure"}),
        WAIT, httpx2.ReadTimeout("test-challenge"),
        httpx2.Response(200, text="""cb({"errno":0, "channel_v":'{"status":1}'});"""), CONFIRM,
        grant(), httpx2.Response(302, headers={"Location": local._MAIN}),
        httpx2.Response(200, headers={"Set-Cookie": "STOKEN=test-pan; Path=/; Secure"}), TOKEN, EMPTY,
    ])
    challenge = asyncio.run(local.start())
    assert challenge.image.startswith("data:image/png;base64,")
    assert qr[0].hostname == "wappass.baidu.com" and parse_qs(qr[0].query)["sign"] == ["test-challenge"]
    assert challenge.verifier == local.BINDING and not challenge.user_code and not challenge.verification_uri
    for step in ("waiting", "waiting", "scanned"):
        assert asyncio.run(local.poll(challenge)) == step
        assert all(req.url.host == "passport.baidu.com" for req in calls)
    result = asyncio.run(local.poll(challenge))
    assert result == {"cookie": "BDUSS=test-login; STOKEN=test-pan"}
    assert all(request.method == "GET" for request in calls)
    assert [r.url.path for r in calls] == [
        "/v2/api/getqrcode", *(["/channel/unicast"] * 4), "/v3/login/main/qrbdusslogin",
        "/v3/login/api/auth/", "/disk/main", "/api/gettemplatevariable", "/api/list",
    ]
    for req in calls[1:5]:
        assert req.url.params["gid"] == calls[0].url.params["gid"]
        assert req.headers["Cookie"] == "BAIDUID=test-device"
    assert calls[-1].url.params["num"] == "1" and calls[-1].url.params["dir"] == "/"
    assert calls[-1].headers["Cookie"] == result["cookie"]
    with pytest.raises(HTTPException) as error:
        asyncio.run(local.poll(challenge))
    assert error.value.status_code == 410
    assert not replies and not challenge.code and not challenge.cookies
    assert not any(word in caplog.text + repr(challenge) for word in PRIVATE)


@pytest.mark.parametrize("response", [
    {"errno": 0, "sign": "bad&extra=true"},
    {"errno": 1, "sign": "test-challenge"},
    {"errno": 0, "sign": "test-challenge", "vcode_str": "test-temporary"},
    httpx2.Response(401), httpx2.Response(429), httpx2.Response(200, content=b"x" * 65537),
    httpx2.Response(302, headers={"Location": "https://other.invalid/login"}),
    httpx2.Response(200, text='{"errno":1,"errno":0,"sign":"test-challenge"}'),
    httpx2.Response(200, text='cb({"errno":0,"sign":"test-challenge"});alert(1)'),
    httpx2.ConnectError("test-challenge"),
])
def test_refuse_bad_or_limited_challenge(server, response):
    calls, replies = server
    replies.append(response)
    with pytest.raises(HTTPException) as error:
        asyncio.run(local.start())
    assert all(word not in error.value.detail for word in PRIVATE)
    assert len(calls) == 1


@pytest.mark.parametrize("sequence", [
    [{"errno": 0, "channel_v": {"status": 2}}],
    [{"errno": 0, "channel_v": {"status": False, "v": "test-temporary"}}],
    [{"errno": 0, "channel_v": {"status": 0}}],
    [{"errno": 0, "channel_v": "missing"}],
    [dict(CONFIRM, channel_id="unexpected")],
    [dict(CONFIRM, captcha="required")],
    [CONFIRM, httpx2.Response(302, headers={"Location": "https://other.invalid/login"})],
    [CONFIRM, grant(), httpx2.Response(403)],
    [CONFIRM, grant(), {"errno": -62, "vcode_img": "test-challenge"}],
    [CONFIRM, grant(), httpx2.Response(301, headers={"Location": "https://other.invalid/"})],
    [CONFIRM, grant(), {}, {}, {"errno": -6}],
    [CONFIRM, grant(), {}, {}, TOKEN, {"errno": -62}],
    [CONFIRM, grant(), {}, {}, TOKEN, {"errno": 0, "list": None}],
    [CONFIRM, grant(), {}, {}, TOKEN, {"errno": 0, "list": ["invalid"]}],
    [CONFIRM, httpx2.Response(200, headers={"Set-Cookie": "BDUSS=test-login; Path=/"}), {}, {}],
])
def test_reject_cancel_wrong_channel_foreign_cookie_and_failed_read(server, sequence, caplog):
    calls, replies = server
    caplog.set_level(logging.DEBUG)
    replies.extend([START, *sequence])
    challenge = asyncio.run(local.start())
    with pytest.raises(HTTPException) as error:
        asyncio.run(local.poll(challenge))
    assert len(calls) == 1 + len(sequence)
    assert all(word not in error.value.detail + caplog.text for word in PRIVATE)


def test_expired_qr_is_not_polled(server):
    calls, replies = server
    replies.append(START)
    challenge = asyncio.run(local.start())
    challenge.deadline = 0
    with pytest.raises(HTTPException) as error:
        asyncio.run(local.poll(challenge))
    assert error.value.status_code == 410 and len(calls) == 1


def test_root_selection_create_and_copy_are_scoped(server, caplog):
    calls, replies = server
    caplog.set_level(logging.DEBUG)
    replies.extend([
        TOKEN, directory(FOLDER), TOKEN, EMPTY, dict(as_row(LEAF), errno=0), directory(LEAF),
        TOKEN, directory(SOURCE), EMPTY, {"errno": 0, "info": [{"errno": 0}]},
    ])
    assert asyncio.run(local.listing("baidu", SESSION, "/")) == [FOLDER]
    assert asyncio.run(local.mkdir("baidu", SESSION, FOLDER.id, NAME)) == LEAF.id
    asyncio.run(local.copy("baidu", SESSION, SOURCE, LEAF.id, NAME + ".mkv"))
    assert not replies
    assert all(req.url.host == "pan.baidu.com" and req.headers["Cookie"] == SESSION["cookie"] for req in calls)
    assert all(word not in caplog.text for word in PRIVATE)
    create, copy = [req for req in calls if req.method == "POST"]
    assert create.url.path == "/api/create"
    assert parse_qs(create.content.decode())["path"] == [LEAF.id]
    assert parse_qs(create.content.decode())["rtype"] == ["0"]
    assert copy.url.path == "/api/filemanager" and copy.url.params["opera"] == "copy"
    assert copy.url.params["ondup"] == "fail"
    assert json.loads(parse_qs(copy.content.decode())["filelist"][0]) == [
        {"path": SOURCE.id, "dest": LEAF.id, "newname": NAME + ".mkv", "ondup": "fail"}
    ]


@pytest.mark.parametrize("result", [
    {"errno": 0, "list": [dict(as_row(FOLDER), path="/其他/家庭")]},
    {"errno": 0, "list": [as_row(FOLDER), dict(as_row(FOLDER), fs_id=3)]},
    {"errno": 0, "list": [dict(as_row(FOLDER), fs_id=0)]},
    {"errno": 0, "list": [as_row(FOLDER)], "total": 2, "has_more": 0},
    {"errno": -6, "errmsg": "test-login"},
])
def test_bad_listing_returns_no_partial_selection(server, result):
    _, replies = server
    replies.extend([TOKEN, result])
    with pytest.raises(SkillError) as error:
        asyncio.run(local.listing("baidu", SESSION, "/"))
    assert all(word not in str(error.value) for word in PRIVATE)


def test_no_write_on_existing_destination_stale_identity_or_traversal(server):
    calls, replies = server
    replies.extend([TOKEN, directory(LEAF), TOKEN, TOKEN, directory(SOURCE), directory(LEAF),
                    TOKEN, directory(SOURCE)])
    actions = [
        local.mkdir("baidu", SESSION, FOLDER.id, NAME),
        local.mkdir("baidu", SESSION, FOLDER.id, "../影片"),
        local.copy("baidu", SESSION, SOURCE, FOLDER.id, NAME + ".mkv"),
        local.copy("baidu", SESSION, Entry(SOURCE.id, SOURCE.name, False, SOURCE.size, "999"), LEAF.id, NAME + ".mkv"),
        local.listing("115", SESSION, "/"), local.listing("baidu", {"AccessToken": "invalid"}, "/"),
    ]
    for action in actions:
        with pytest.raises(SkillError):
            asyncio.run(action)
    assert not replies and all(req.method == "GET" for req in calls)


def test_unsure_creation_rechecks_provider_identity(server):
    calls, replies = server
    replies.extend([TOKEN, EMPTY, dict(as_row(LEAF), errno=0, fs_id=42), directory(LEAF)])
    with pytest.raises(SkillError):
        asyncio.run(local.mkdir("baidu", SESSION, FOLDER.id, NAME))
    assert len([req for req in calls if req.method == "POST"]) == 1


def test_async_copy_response_is_not_success(server):
    calls, replies = server
    replies.extend([TOKEN, directory(SOURCE), EMPTY, {"errno": 0, "taskid": 111, "info": [{"errno": 0}]}])
    with pytest.raises(SkillError):
        asyncio.run(local.copy("baidu", SESSION, SOURCE, LEAF.id, NAME + ".mkv"))
    assert len([req for req in calls if req.method == "POST"]) == 1
