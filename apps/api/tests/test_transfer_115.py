import asyncio
from urllib.parse import parse_qs

import httpx2
import pytest

from app.transfer_115 import transfer
from app.transfer_types import Account, Outcome, Share

ACCOUNT = Account("sample=fake-session", "73")
SHARE = Share("example", "X4yz")
FILE = {"fid": "11", "cid": "0", "n": "家庭影片.mp4", "s": "120", "sha": "abc"}
FOLDER = {"cid": "12", "n": "旅行照片"}
SAVED = {**FILE, "cid": "73", "fid": "21"}
ACCEPTED = {"state": True}


def snap(*entries, total=None):
    return {"state": True, "data": {"count": len(entries) if total is None else total, "list": entries}}


def folder(*entries, cid="73", total=None):
    return {"state": True, "cid": cid, "count": len(entries) if total is None else total, "data": entries}


def run(*responses, account=ACCOUNT, share=SHARE):
    requests = []
    replies = iter(responses)

    def handler(request):
        assert request.url.scheme == "https" and request.url.host == "webapi.115.com"
        assert request.headers["Cookie"] == account.credential
        assert account.credential not in str(request.url)
        requests.append(request)
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, httpx2.Response) else httpx2.Response(200, json=reply)

    async def call():
        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(handler), follow_redirects=False, trust_env=False,
        ) as client:
            return await transfer(client, share, account)

    result = asyncio.run(call())
    if result.status not in ("saved", "submitted"):
        assert result.roots == ()
    assert sum(request.method == "POST" for request in requests) <= 1
    assert next(replies, None) is None
    return result, requests


def test_top_level_pages_and_both_item_kinds_are_received_once_then_verified():
    other = {"cid": "99", "n": "其他目录"}
    result, requests = run(
        snap(FILE, total=2), snap(FOLDER, total="2"),
        folder(other), ACCEPTED,
        folder(other, SAVED, total=3), folder({**FOLDER, "cid": "22"}, total=3),
    )
    assert result == Outcome("saved")
    assert result.roots == (FILE["n"], FOLDER["n"])
    assert FILE["n"] not in repr(result)
    assert [(req.method, req.url.path) for req in requests] == [
        ("GET", "/share/snap"), ("GET", "/share/snap"), ("GET", "/files"),
        ("POST", "/share/receive"), ("GET", "/files"), ("GET", "/files"),
    ]
    assert requests[1].url.params["offset"] == "1" and requests[-1].url.params["offset"] == "2"
    for req in requests[:2]:
        assert req.url.params["receive_code"] == SHARE.code
        assert req.url.params["share_code"] == SHARE.share_id and req.url.params["cid"] == "0"
    for req in (requests[2], *requests[4:]):
        assert req.url.params["cid"] == ACCOUNT.destination and "receive_code" not in req.url.params
    assert parse_qs(requests[3].content.decode()) == {
        "file_id": ["11,12"], "cid": ["73"], "share_code": ["example"], "receive_code": ["X4yz"],
    }


def test_explicit_root_and_optional_code():
    result, requests = run(
        snap(FILE), folder(cid=0), ACCEPTED, folder({**SAVED, "cid": "0"}, cid=0),
        account=Account(ACCOUNT.credential, "0"), share=Share("example"),
    )
    assert result.status == "saved"
    data = parse_qs(requests[2].content.decode(), keep_blank_values=True)
    assert data["cid"] == ["0"] and data["receive_code"] == [""]


@pytest.mark.parametrize("replies, reason", [
    ([snap()], "empty"),
    ([snap(FILE, total=501)], "limit"),
    ([snap(FILE, total=2), snap(total=2)], "service"),
    ([snap(FILE, total=2), snap(FILE, total=2)], "service"),
    ([snap(FILE, total=2), snap(FOLDER, total=3)], "service"),
    ([snap({**FILE, "fid": "11,22"})], "service"),
    ([snap(FILE), folder(cid=0)], "destination"),
    ([snap(FILE), folder(SAVED)], "conflict"),
    ([snap(FILE), folder(total=2)], "service"),
    ([snap(FILE), httpx2.Response(405, text="challenge")], "blocked"),
    ([httpx2.Response(302, headers={"Location": "https://elsewhere.invalid/"})], "service"),
    ([httpx2.ConnectError("private")], "network"),
    ([{"state": False, "error": "请输入访问码"}], "code"),
    ([{"state": False, "error": "请登录"}], "auth"),
    ([{"state": False, "error": "分享已失效"}], "expired"),
])
def test_invalid_or_incomplete_preflight_never_writes(replies, reason):
    result, requests = run(*replies)
    assert result == Outcome("failed", reason)
    assert all(request.method == "GET" for request in requests)


@pytest.mark.parametrize("account, share, reason", [
    (Account(ACCOUNT.credential, ""), SHARE, "destination"),
    (Account(ACCOUNT.credential, "-1"), SHARE, "destination"),
    (Account("a=b\r\nc=d", "73"), SHARE, "auth"),
    (ACCOUNT, Share("../other"), "invalid"),
    (ACCOUNT, Share("example", "code&x"), "code"),
])
def test_invalid_inputs_stop_before_network(account, share, reason):
    assert run(account=account, share=share) == (Outcome("failed", reason), [])


@pytest.mark.parametrize("reply, expected", [
    (httpx2.ReadTimeout("private"), Outcome("unknown", "network")),
    (httpx2.Response(500, text="private"), Outcome("unknown", "service")),
    (httpx2.Response(302, headers={"Location": "https://elsewhere.invalid/"}), Outcome("unknown", "service")),
    ({"error": "private"}, Outcome("unknown", "service")),
    ({"state": False, "error": "文件已接收，无需重复接收！"}, Outcome("failed", "conflict")),
    ({"state": False, "error": "空间不足"}, Outcome("failed", "limit")),
    ({"state": False, "error": "安全验证"}, Outcome("failed", "blocked")),
])
def test_write_failures_do_not_retry_or_expose_remote_errors(reply, expected):
    result, requests = run(snap(FILE), folder(), reply)
    assert result == expected and len(requests) == 3


@pytest.mark.parametrize("postcheck", [
    folder(), folder({**SAVED, "sha": "different"}), folder({**SAVED, "s": "999"}),
    folder({"cid": "99", "n": FILE["n"]}), httpx2.ReadTimeout("private"), httpx2.Response(403),
])
def test_acceptance_is_not_confirmation(postcheck):
    result, _ = run(snap(FILE), folder(), ACCEPTED, postcheck)
    assert result == Outcome("submitted")


@pytest.mark.parametrize("postcheck", [folder(), httpx2.ReadTimeout("private")])
def test_accepted_pending_share_keeps_original_names_for_independent_check(postcheck):
    result, _ = run(snap(FOLDER, FILE), folder(), ACCEPTED, postcheck)
    assert result.status == "submitted"
    assert result.roots == (FOLDER["n"], FILE["n"])


@pytest.mark.parametrize("postcheck", [
    folder({**SAVED, "sha": "mismatch"}), folder({**SAVED, "s": "999"}),
    folder({"cid": "99", "n": FILE["n"]}), folder(cid="0"),
    folder(SAVED, {**SAVED, "fid": "92"}),
])
def test_inconsistent_target_never_produces_mount_names(postcheck):
    result, _ = run(snap(FILE), folder(), ACCEPTED, postcheck)
    assert result.status == "submitted" and result.roots == ()


def test_partial_arrival_is_not_a_mountable_result():
    result, _ = run(snap(FILE, FOLDER), folder(), ACCEPTED, folder(SAVED))
    assert result.status == "submitted" and result.roots == ()


def test_suspicious_path_cannot_be_passed_to_mount():
    bad = {**FOLDER, "n": "../其他"}
    result, _ = run(snap(FILE, bad), folder(), ACCEPTED, folder(SAVED, {**bad, "cid": "24"}))
    assert result.roots == ()
