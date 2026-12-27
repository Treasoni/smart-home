"""Synthetic Open API responses only. No vendor account or socket is used."""
import asyncio
import json
import logging
from unittest.mock import AsyncMock, call
from urllib.parse import parse_qs

import httpx2
import pytest

from app import fnos_skill_open as adapter
from app.fnos_skill_types import Entry, SkillError

BAIDU = {"AccessToken": "test.private", "refresh_token": "test.refresh",
         "client_id": "example-id", "client_secret": "test-secret"}
PAN = {"access_token": "test.private", "refresh_token": "test.refresh", "root_folder_id": "0"}
VIDEO = "电影.2025.1080p.MKV"
BD_FILE = Entry("/待整理/" + VIDEO, VIDEO, False, 123, identity="9007199254740999")
FILE = Entry("1234", VIDEO, False, 123)


@pytest.fixture
def server(monkeypatch):
    calls, queue = [], []
    real = httpx2.AsyncClient

    def handle(req):
        assert req.url.scheme == "https"
        calls.append((req.url, req.method, parse_qs(req.content.decode())))
        if req.url.host == "proapi.115.com":
            assert req.headers["Authorization"] == "Bearer test.private"
            assert "access_token" not in req.url.params
        elif req.url.host == "pan.baidu.com":
            assert req.url.params["access_token"] == "test.private"
            assert req.url.path == "/rest/2.0/xpan/file"
            assert "Authorization" not in req.headers
        else:
            assert req.url.host in ("passportapi.115.com", "openapi.baidu.com")
            assert req.method == "POST" and not req.url.query
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, httpx2.Response) else httpx2.Response(200, json=reply)

    def client(**kwargs):
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return real(transport=httpx2.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx2, "AsyncClient", client)
    monkeypatch.setattr(adapter, "_pace_115", AsyncMock())
    return calls, queue


def test_115_requests_share_two_slots_per_second(monkeypatch):
    pause = AsyncMock()
    monkeypatch.setattr(adapter, "_next_115", 0.0)
    monkeypatch.setattr(adapter, "monotonic", lambda: 10.0)
    monkeypatch.setattr(adapter.asyncio, "sleep", pause)

    async def reserve():
        await asyncio.gather(*(adapter._pace_115() for _ in range(3)))

    asyncio.run(reserve())
    assert pause.await_args_list == [call(0.5), call(1.0)]


def baidu(entry):
    return {"path": entry.id, "size": entry.size, "isdir": int(entry.folder), "server_filename": entry.name,
            "fs_id": int(entry.identity)}


def pan(entry):
    return {"fid": entry.id, "pid": "0", "fn": entry.name, "fc": "0" if entry.folder else "1", "fs": entry.size}


def page(*entries, **other):
    return {**{"state": True, "code": 0, "count": len(entries), "offset": 0, "cid": 0,
               "data": [pan(entry) for entry in entries]}, **other}


def test_baidu_paginate_mkdir_copy(server, monkeypatch, caplog):
    calls, replies = server
    monkeypatch.setattr(adapter, "_PAGE", 1)
    folder = Entry("/待整理/下级", "下级", True, identity="36")
    dest = "/影视库/电影 (2025)"
    name = "电影 (2025).mkv"
    replies.extend([{"errno": 0, "list": [baidu(folder)]}, {"errno": 0, "list": [baidu(BD_FILE)]},
                    {"errno": 0, "list": []}, {"errno": 0, "path": dest, "isdir": 1, "fs_id": 35},
                    {"errno": 0, "info": [{"errno": 0}]}])
    with caplog.at_level(logging.DEBUG):
        assert asyncio.run(adapter.listing("baidu", BAIDU, "/待整理")) == [folder, BD_FILE]
        assert asyncio.run(adapter.mkdir("baidu", BAIDU, "/影视库", "电影 (2025)")) == dest
        asyncio.run(adapter.copy("baidu", BAIDU, BD_FILE, dest, name))
    assert [(u.params["method"], m) for u, m, _ in calls] == [
        ("list", "GET"), ("list", "GET"), ("list", "GET"), ("create", "POST"), ("filemanager", "POST")]
    assert [int(u.params["start"]) for u, _, _ in calls[:3]] == [0, 1, 2]
    assert all(u.params["dir"] == "/待整理" for u, _, _ in calls[:3])
    assert calls[-2][2] == {"isdir": ["1"], "path": [dest], "rtype": ["0"]}
    url, _, fields = calls[-1]
    assert url.params["opera"] == "copy" and fields["async"] == ["0"] and fields["ondup"] == ["fail"]
    assert json.loads(fields["filelist"][0]) == [{"path": BD_FILE.id, "dest": dest, "newname": name, "ondup": "fail"}]
    assert not replies and "test.private" not in caplog.text
    adapter._pace_115.assert_not_awaited()


def test_baidu_listing_detects_same_path_same_size_replacement(server):
    folder = Entry("/待整理/下级", "下级", True, identity="42")
    originals = [baidu(folder), baidu(BD_FILE)]
    changes = [dict(originals[0], fs_id="70"), dict(originals[1], fs_id=71)]
    server[1].extend([{"errno": 0, "list": originals}, {"errno": 0, "list": changes}])
    before = asyncio.run(adapter.listing("baidu", BAIDU, "/待整理"))
    after = asyncio.run(adapter.listing("baidu", BAIDU, "/待整理"))
    assert before == [folder, BD_FILE]
    assert [e.identity for e in after] == ["70", "71"]
    for old, new in zip(before, after):
        assert old.id == new.id and old.size == new.size and old != new


def test_115_paginate_mkdir_copy_no_rename(server, monkeypatch):
    calls, replies = server
    monkeypatch.setattr(adapter, "_PAGE", 1)
    folder = Entry("44", "电影", True)
    replies.extend([page(folder, count=2), page(FILE, count=2, offset=1),
                    {"state": True, "data": {"file_name": "片名", "file_id": "345"}}, {"state": True}])
    assert asyncio.run(adapter.listing("115", PAN, "0")) == [folder, FILE]
    assert asyncio.run(adapter.mkdir("115", PAN, "44", "片名")) == "345"
    asyncio.run(adapter.copy("115", PAN, FILE, "345", FILE.name))
    assert [(u.path, m) for u, m, _ in calls] == [
        ("/open/ufile/files", "GET"), ("/open/ufile/files", "GET"),
        ("/open/folder/add", "POST"), ("/open/ufile/copy", "POST")]
    assert [u.params["offset"] for u, _, _ in calls[:2]] == ["0", "1"]
    assert all(u.params["show_dir"] == "1" and u.params["cur"] == "1" for u, _, _ in calls[:2])
    assert calls[-2][2] == {"pid": ["44"], "file_name": ["片名"]}
    assert calls[-1][2] == {"pid": ["345"], "file_id": ["1234"], "no_dupli": ["1"]}
    assert not replies
    assert adapter._pace_115.await_count == 4


@pytest.mark.parametrize("reply", [
    page(FILE, count=2), page(FILE, count=2001), page(FILE, cid=2), page(FILE, offset=1), page(FILE, FILE),
    page(FILE, state=False), page(FILE, data=[dict(pan(FILE), pid=44)]), page(FILE, data=[dict(pan(FILE), fc=2)]),
    page(FILE, data=[dict(pan(FILE), fs=-1)]), page(FILE, data=[dict(pan(FILE), fn="../x.mkv")]),
    page(FILE, data=[dict(pan(FILE), fid="0")]), page(FILE, data=[dict(pan(FILE), aid="7")]),
])
def test_115_invalid_or_incomplete_listing(server, reply):
    server[1].append(reply)
    with pytest.raises(SkillError):
        asyncio.run(adapter.listing("115", PAN, "0"))


@pytest.mark.parametrize("reply", [
    {"errno": -1, "list": []}, {"errno": 0, "list": [], "has_more": 1}, {"errno": 0, "list": [None]},
    {"errno": 0, "list": [dict(baidu(BD_FILE), path="/其他/" + VIDEO)]},
    {"errno": 0, "list": [dict(baidu(BD_FILE), size="-1")]},
    {"errno": 0, "list": [dict(baidu(BD_FILE), fs_id=0)]},
    {"errno": 0, "list": [{k: v for k, v in baidu(BD_FILE).items() if k != "fs_id"}]},
    {"errno": 0, "list": [baidu(BD_FILE), dict(baidu(BD_FILE), path="/待整理/其他", server_filename="其他")]},
    {"errno": 0, "list": [baidu(BD_FILE), baidu(BD_FILE)]},
    httpx2.Response(200, content=b"x" * (2 * 1024 * 1024 + 1)),
])
def test_baidu_invalid_or_incomplete_listing(server, reply):
    server[1].append(reply)
    with pytest.raises(SkillError):
        asyncio.run(adapter.listing("baidu", BAIDU, "/待整理"))


def test_bad_targets_or_credentials_never_reach_provider(server):
    for operation in (
        adapter.listing("baidu", PAN, "/"), adapter.listing("115", BAIDU, "0"),
        adapter.listing("other", PAN, "0"), adapter.mkdir("115", PAN, "0", "电影"),
        adapter.mkdir("baidu", BAIDU, "/", "电影"), adapter.mkdir("baidu", BAIDU, "/影视库", "../x"),
        adapter.copy("115", PAN, FILE, "0", FILE.name), adapter.copy("115", PAN, FILE, "1234", FILE.name),
        adapter.copy("115", PAN, FILE, "77", "新文件.mkv"), adapter.copy("115", PAN, FILE, "77,88", FILE.name),
        adapter.copy("baidu", BAIDU, BD_FILE, "/影视库", "错误.exe"),
        adapter.copy("baidu", BAIDU, BD_FILE, "/待整理", "电影.mkv"),
        adapter.copy("baidu", BAIDU, BD_FILE, "/影视库/%2E", "电影.mkv"),
    ):
        with pytest.raises(SkillError):
            asyncio.run(operation)
    assert not server[0]


@pytest.mark.parametrize("drive,auth,parent,reply", [
    ("baidu", BAIDU, "/库", {"errno": -8}), ("baidu", BAIDU, "/库", {"errno": 0, "path": "/库/其他"}),
    ("115", PAN, "44", {"state": True, "data": {"file_name": "电影", "file_id": "44"}}),
    ("115", PAN, "44", {"state": True, "data": {"file_name": "其他", "file_id": "45"}}),
])
def test_wrong_or_conflicting_folder_rejected(server, drive, auth, parent, reply):
    server[1].append(reply)
    with pytest.raises(SkillError):
        asyncio.run(adapter.mkdir(drive, auth, parent, "电影"))
    assert len(server[0]) == 1


@pytest.mark.parametrize("reply", [
    {"errno": 0, "info": [{"errno": -8}]}, {"errno": 0, "taskid": 123}, {"errno": 0, "info": []},
    httpx2.ReadTimeout("test.private"), httpx2.Response(302, headers={"Location": "https://other.example"}),
    httpx2.Response(401, text="test.private"), httpx2.Response(429, text="test.private"),
])
def test_uncertain_copy_never_retried(server, reply, caplog):
    server[1].append(reply)
    with caplog.at_level(logging.DEBUG), pytest.raises(SkillError) as exc:
        asyncio.run(adapter.copy("baidu", BAIDU, BD_FILE, "/影视库/电影", VIDEO))
    assert len(server[0]) == 1 and "test.private" not in str(exc.value) + caplog.text


@pytest.mark.parametrize("drive,auth,key", [("baidu", BAIDU, "AccessToken"), ("115", PAN, "access_token")])
def test_refresh_rotates_both_credentials_or_fails_closed(server, drive, auth, key):
    calls, replies = server
    payload = {"access_token": "new.access", "refresh_token": "new.refresh", "expires_in": 7200}
    replies.extend([{"code": 0, "data": payload} if drive == "115" else dict(payload, scope="basic,netdisk"),
                    {"code": 0, "data": {}} if drive == "115" else dict(payload, scope="basic")])
    new = asyncio.run(adapter.refresh(drive, auth))
    assert new == {**auth, key: "new.access", "refresh_token": "new.refresh", "_expires_in": 7200}
    assert auth[key] == "test.private" and auth["refresh_token"] == "test.refresh"
    url, _, fields = calls[0]
    if drive == "115":
        assert url.path == "/open/refreshToken" and fields == {"refresh_token": ["test.refresh"]}
    else:
        assert url.path == "/oauth/2.0/token"
        assert fields == {"refresh_token": ["test.refresh"], "client_id": ["example-id"],
                          "client_secret": ["test-secret"], "grant_type": ["refresh_token"]}
    with pytest.raises(SkillError):
        asyncio.run(adapter.refresh(drive, auth))
    assert len(calls) == 2
