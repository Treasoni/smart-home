"""Offline Baidu web QR and media folder contract. No browser, account or network."""
import asyncio
import gzip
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
SESSION = {"cookie": "PANWEB=1; BDUSS=test-login"}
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
        assert req.url.scheme == "https" and req.url.host in ("passport.baidu.com", "pan.baidu.com", "wappass.baidu.com")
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
    assert result == {"cookie": "PANWEB=1; BDUSS=test-login; STOKEN=test-pan"}
    assert all(request.method == "GET" for request in calls)
    assert [r.url.path for r in calls] == [
        "/v2/api/getqrcode", *(["/channel/unicast"] * 4), "/v3/login/main/qrbdusslogin",
        "/v3/login/api/auth/", "/disk/main", "/api/gettemplatevariable", "/api/list",
    ]
    for req in calls[1:5]:
        assert req.url.params["gid"] == calls[0].url.params["gid"]
        assert set(req.headers["Cookie"].split("; ")) == {"PANWEB=1", "BAIDUID=test-device"}
    assert all("Mozilla/5.0" in req.headers["User-Agent"] for req in calls)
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


@pytest.mark.parametrize("callback", [
    r"""cb({'errno':0,'channel_v':'{\"status\":0,\"v\":\"test-temporary\"}'});""",
    r"""cb({"errno":0,'channel_v':'{"status":0,\n"v":"test-temporary"}'});""",
    r"""cb({'errno':0,'msg':"it's ok",'channel_v':'{"status":0,"v":"test-temporary"}'});""",
])
def test_confirm_escaped_channel_and_first_party_landing(server, callback, caplog):
    calls, replies = server
    caplog.set_level(logging.DEBUG)
    replies.extend([
        START, httpx2.Response(200, text=callback), grant(),
        httpx2.Response(302, headers={"Location": local._MAIN + "?from=login#/index"}),
        httpx2.Response(200, headers={"Set-Cookie": "BDUSS=test-login; Path=/; Secure"}), TOKEN, EMPTY,
    ])
    challenge = asyncio.run(local.start())
    assert asyncio.run(local.poll(challenge)) == SESSION
    assert not replies and not challenge.code
    assert calls[2].url.params["bduss"] == "test-temporary"
    assert str(calls[4].url) == local._MAIN + "?from=login"
    assert calls[-1].headers["Cookie"] == SESSION["cookie"]
    assert not any(word in caplog.text for word in PRIVATE)


@pytest.mark.parametrize(("sequence", "message"), [
    ([httpx2.Response(200, text=r"""cb({'errno':0,'channel_v':'{\"status\":0,\"v\":\"test-temporary\"}'});evil()""")],
     local._CHANNEL),
    ([httpx2.Response(200, text=r"""cb({'errno':0,'channel_v':'{\"status\":0,\"status\":1}'});""")],
     local._CHANNEL),
    ([CONFIRM, grant(), httpx2.Response(302, headers={"Location": "https://pan.baidu.com.bad.test/disk/main"})],
     local._AUTH),
    ([CONFIRM, grant(), httpx2.Response(302, headers={"Location": "http://pan.baidu.com/disk/main"})],
     local._AUTH),
    ([CONFIRM, httpx2.ReadTimeout("test-temporary")], local._EXCHANGE),
    ([CONFIRM, grant(), {}, httpx2.Response(502)], local._LANDING),
    ([CONFIRM, {"errInfo": {"no": "310004"}}], local._EXPIRED),
    ([CONFIRM, {"code": 310005}], local._EXPIRED),
    ([CONFIRM, httpx2.Response(200, text='{"errInfo":{"no":"310005"},"code":"310005"}',
                               headers={"Content-Type": "text/html"})], local._EXPIRED),
    ([CONFIRM, httpx2.Response(200, text='{"captcha":true}',
                               headers={"Content-Type": "text/html"})], local._LIMITED),
    ([CONFIRM, grant(), {}, httpx2.Response(200, headers={"Set-Cookie": "BDUSS=other; Path=/; Secure"})],
     local._SESSION),
    ([CONFIRM, {}, {}, {}], local._SESSION),
    ([CONFIRM, grant(), {}, {}, TOKEN, {"errno": -6}], local._PROBE),
    ([CONFIRM, grant(), {}, {}, TOKEN, httpx2.Response(200, text="test-login")], local._PROBE),
    ([CONFIRM, grant(), {}, {}, TOKEN, {"errno": -62}], local._LIMITED),
])
def test_confirm_problems_identify_the_stage_without_leaking_or_retrying(server, sequence, message, caplog):
    calls, replies = server
    caplog.set_level(logging.DEBUG)
    replies.extend([START, *sequence])
    challenge = asyncio.run(local.start())
    with pytest.raises(HTTPException) as failure:
        asyncio.run(local.poll(challenge))
    assert failure.value.detail == message and not replies
    assert all(word not in failure.value.detail + caplog.text for word in PRIVATE)
    assert len(calls) == 1 + len(sequence)
    if sequence[0] == CONFIRM:
        assert not challenge.code and not challenge.cookies


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_exchange_accepts_first_party_drive_redirects(server, code):
    calls, replies = server
    replies.extend([
        START, CONFIRM,
        httpx2.Response(code, headers=[
            ("Location", "https://pan.baidu.com/disk/home?from=qr#/home"),
            ("Set-Cookie", "BDUSS=test-login; Domain=.baidu.com; Path=/; HttpOnly; Secure"),
        ]),
        httpx2.Response(302, headers={"Location": local._MAIN + "?from=login"}),
        httpx2.Response(200, text="<html></html>", headers=[
            ("Content-Type", "text/html"), ("Set-Cookie", "STOKEN=test-pan; Path=/; Secure"),
        ]),
        TOKEN, EMPTY,
    ])
    challenge = asyncio.run(local.start())
    assert asyncio.run(local.poll(challenge)) == {"cookie": "PANWEB=1; BDUSS=test-login; STOKEN=test-pan"}
    assert calls[2].url.path == "/v3/login/main/qrbdusslogin"
    assert calls[3].url.path == "/v3/login/api/auth/"
    assert str(calls[4].url) == local._MAIN + "?from=login"
    assert calls[-1].url.path == "/api/list" and not replies


def test_relative_landing_redirect_keeps_first_party_host(server):
    calls, replies = server
    replies.extend([
        START, CONFIRM, grant(),
        httpx2.Response(302, headers={"Location": "https://pan.baidu.com/disk/home?from=qr"}),
        httpx2.Response(302, headers={"Location": "/disk/main?from=login"}),
        httpx2.Response(200, text="<html></html>", headers=[
            ("Content-Type", "text/html"), ("Set-Cookie", "STOKEN=test-pan; Path=/; Secure"),
        ]),
        TOKEN, EMPTY,
    ])
    challenge = asyncio.run(local.start())
    assert asyncio.run(local.poll(challenge)) == {"cookie": "PANWEB=1; BDUSS=test-login; STOKEN=test-pan"}
    assert str(calls[4].url) == "https://pan.baidu.com/disk/home?from=qr"
    assert str(calls[5].url) == "https://pan.baidu.com/disk/main?from=login"
    assert calls[-1].url.path == "/api/list" and not replies


@pytest.mark.parametrize("status", [502, 503, 504])
def test_long_poll_gateway_errors_are_retried(server, status):
    calls, replies = server
    replies.extend([START, httpx2.Response(status), WAIT])
    challenge = asyncio.run(local.start())
    assert asyncio.run(local.poll(challenge)) == "waiting"
    assert asyncio.run(local.poll(challenge)) == "waiting"
    assert len(calls) == 3 and not replies


def test_confirm_prefers_drive_scoped_token_and_ignores_empty_optional_cookie(server, caplog):
    calls, replies = server
    caplog.set_level(logging.DEBUG)
    replies.extend([
        START, CONFIRM, grant(),
        httpx2.Response(302, headers=[
            ("Location", local._MAIN + "?req=test-temporary%2B%3D#ignored"),
            ("Set-Cookie", "STOKEN=test-passport; Domain=.baidu.com; Path=/; Secure"),
        ]),
        httpx2.Response(200, content=gzip.compress(b"<html></html>"), headers=[
            ("Content-Encoding", "gzip"), ("Content-Type", "text/html"),
            ("Set-Cookie", "STOKEN=test-drive; Path=/; Secure"),
            ("Set-Cookie", "PANPSC=; Path=/; Secure"),
        ]), TOKEN, EMPTY,
    ])
    challenge = asyncio.run(local.start())
    saved = asyncio.run(local.poll(challenge))
    assert set(saved["cookie"].split("; ")) == {"PANWEB=1", "BDUSS=test-login", "STOKEN=test-drive"}
    assert calls[4].url.params["req"] == "test-temporary+="
    assert calls[-1].headers["Cookie"] == saved["cookie"] and not replies
    assert not any(word in caplog.text for word in PRIVATE + ("test-drive",))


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


# This is the intermediate callback seen on the first-party auth endpoint.
MOBILE = ("https://wappass.baidu.com/v3/login/api/auth?notjump=1&return_type=5"
          "&tpl=netdisk&u=https%3A%2F%2Fpan.baidu.com%2Fdisk%2Fmain")


def redirect(to):
    return httpx2.Response(302, headers={"Location": to})


def test_mobile_passport_handoff_then_drive_read(server, caplog):
    calls, replies = server
    caplog.set_level(logging.DEBUG)
    replies.extend([
        START, CONFIRM, grant(), redirect(MOBILE),
        httpx2.Response(302, headers={"Location": local._MAIN + "?errno=0&state=ok#/index",
                                     "Set-Cookie": "STOKEN=test-wap; Path=/; Secure"}),
        httpx2.Response(200, headers={"Set-Cookie": "STOKEN=test-pan; Path=/; Secure"}), TOKEN, EMPTY,
    ])
    qr = asyncio.run(local.start())
    saved = asyncio.run(local.poll(qr))
    assert not replies and not qr.code and not qr.cookies
    assert saved == {"cookie": "PANWEB=1; BDUSS=test-login; STOKEN=test-pan"}
    assert calls[2].url.params["u"] == local._MAIN
    assert str(calls[4].url) == MOBILE
    assert "BDUSS=test-login" in calls[4].headers["Cookie"]
    assert "test-passport" not in calls[4].headers["Cookie"]
    assert str(calls[5].url) == local._MAIN + "?errno=0&state=ok"
    assert calls[-1].url.path == "/api/list" and calls[-1].headers["Cookie"] == saved["cookie"]
    assert all("test-temporary" not in str(call.url) for call in calls[3:])
    assert not any(part in caplog.text for part in PRIVATE + ("test-pan", "test-wap"))


@pytest.mark.parametrize("destination", [
    MOBILE.replace("wappass.baidu.com", "wappass.baidu.com.invalid"),
    MOBILE.replace("https:", "http:"), MOBILE.replace("/auth?", "/other?"),
    MOBILE.replace("pan.baidu.com", "external.invalid"), MOBILE.replace("notjump=1", "notjump=0"),
    MOBILE + "&u=https://external.invalid", MOBILE + "#extra",
    MOBILE.replace("netdisk", "other"), MOBILE + "&bduss=test-temporary",
])
def test_mobile_handoff_rejects_unexpected_destinations(server, destination):
    calls, replies = server
    replies.extend([START, CONFIRM, grant(), redirect(destination)])
    qr = asyncio.run(local.start())
    with pytest.raises(HTTPException) as error:
        asyncio.run(local.poll(qr))
    assert error.value.detail == local._AUTH and len(calls) == 4


@pytest.mark.parametrize(("response", "detail"), [
    (redirect(MOBILE), local._MOBILE),
    (redirect("https://other.invalid/"), local._MOBILE),
    (httpx2.Response(429), local._LIMITED),
    ({"captcha": True}, local._LIMITED),
    (httpx2.ConnectError("test-temporary"), local._MOBILE),
])
def test_mobile_challenge_or_loop_stops_before_grant(server, response, detail):
    calls, replies = server
    replies.extend([START, CONFIRM, grant(), redirect(MOBILE), response])
    qr = asyncio.run(local.start())
    with pytest.raises(HTTPException) as error:
        asyncio.run(local.poll(qr))
    assert error.value.detail == detail and len(calls) == 5 and not qr.code
