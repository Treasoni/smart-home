import asyncio

import httpx2
import pytest

from app import transfer_115 as pan
from app.transfer_types import Share

HEADERS = {"Cookie": "sample=fake-session"}
SHARE = Share("example", "X4yz")
FILE = {"fid": "11", "cid": "0", "n": "家庭影片.mp4", "s": "120", "sha": "abc"}
FOLDER = {"cid": "12", "n": "旅行照片"}


def snap(*entries, total=None):
    return {"state": True, "data": {"count": len(entries) if total is None else total, "list": entries}}


def folder(*entries, cid="73", total=None):
    return {"state": True, "cid": cid, "count": len(entries) if total is None else total, "data": entries}


def run(*responses, share=SHARE):
    requests = []
    replies = iter(responses)

    def handler(request):
        assert request.url.scheme == "https" and request.url.host == "webapi.115.com"
        assert request.headers["Cookie"] == HEADERS["Cookie"]
        assert HEADERS["Cookie"] not in str(request.url)
        assert request.method == "GET"
        requests.append(request)
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, httpx2.Response) else httpx2.Response(200, json=reply)

    async def call():
        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(handler), follow_redirects=False, trust_env=False,
        ) as client:
            return await pan._listing(client, HEADERS, share=share, cid="" if share else "73")

    return asyncio.run(call()), requests


def test_share_pagination_keeps_file_and_folder_ids_distinct():
    entries, requests = run(snap(FILE, total=2), snap(FOLDER, total="2"))
    assert [(row.id, row.folder) for row in entries] == [("11", False), ("12", True)]
    assert entries[0].sha == "abc" and entries[0].size == "120"
    assert [req.url.params["offset"] for req in requests] == ["0", "1"]
    for req in requests:
        assert req.url.path == "/share/snap"
        assert req.url.params["receive_code"] == SHARE.code
        assert req.url.params["share_code"] == SHARE.share_id and req.url.params["cid"] == "0"
    assert run(snap())[0] == []


def test_target_listing_rejects_fallback_to_root():
    entries, (request,) = run(folder(FILE), share=None)
    assert entries[0].id == "11"
    assert request.url.path == "/files" and request.url.params["cid"] == "73"
    assert "receive_code" not in request.url.params
    with pytest.raises(pan._Refused) as error:
        run(folder(cid=0), share=None)
    assert error.value.reason == "destination"


@pytest.mark.parametrize("reply, reason", [
    (snap(FILE, total=501), "limit"),
    (httpx2.Response(405, text="challenge"), "blocked"),
    ({"state": False, "error": "请输入访问码"}, "code"),
    ({"state": False, "error": "请登录"}, "auth"),
    ({"state": False, "error": "分享已失效"}, "expired"),
])
def test_refused_listing(reply, reason):
    with pytest.raises(pan._Refused) as error:
        run(reply)
    assert error.value.reason == reason


@pytest.mark.parametrize("replies", [
    [snap(FILE, total=2), snap(total=2)], [snap(FILE, total=2), snap(FILE, total=2)],
    [snap(FILE, total=2), snap(FOLDER, total=3)], [snap({**FILE, "fid": "11,22"})],
    [httpx2.Response(302, headers={"Location": "https://elsewhere.invalid/"})],
])
def test_incomplete_or_invalid_share_rejected(replies):
    with pytest.raises(ValueError):
        run(*replies)
