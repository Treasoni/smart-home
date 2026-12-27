import asyncio
import json

import httpx2
import pytest

from app import transfer_quark
from app.transfer_types import Account, Outcome, Share


SHARE = Share("example-id", "Ab12")
ACCOUNT = Account("session=private-cookie", "a" * 32)
TOKEN = {"code": 0, "status": 200, "data": {"stoken": "private+stoken=="}}
ACCEPTED = {"code": 0, "status": 200, "data": {"task_id": "private-task"}}
SAVED = {"code": 0, "status": 200, "data": {"status": 2}}


def page(start=1, count=1, total=1):
    return {
        "code": 0, "status": 200, "metadata": {"_total": total},
        "data": {"list": [
            {"fid": f"f{i}", "share_fid_token": f"token-{i}", "file_name": f"private-title-{i}"}
            for i in range(start, start + count)
        ]},
    }


@pytest.fixture
def run(monkeypatch):
    async def no_delay(seconds):
        assert seconds > 0

    monkeypatch.setattr(transfer_quark.asyncio, "sleep", no_delay)

    def execute(*replies, share=SHARE, account=ACCOUNT):
        requests = []
        queue = list(replies)

        def handler(req):
            assert req.url.scheme == "https" and req.url.host == "drive-pc.quark.cn"
            assert req.headers["Cookie"] == account.credential
            assert req.url.params["pr"] == "ucpro" and req.url.params["fr"] == "pc"
            requests.append(req)
            reply = queue.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply if isinstance(reply, httpx2.Response) else httpx2.Response(200, json=reply)

        async def invoke():
            async with httpx2.AsyncClient(
                transport=httpx2.MockTransport(handler), follow_redirects=False, trust_env=False,
            ) as client:
                return await transfer_quark.transfer(client, share, account)

        outcome = asyncio.run(invoke())
        assert not queue
        assert "private" not in repr(outcome)
        if outcome.status not in ("saved", "submitted"):
            assert outcome.roots == ()
        assert sum(r.url.path.endswith("/save") for r in requests) <= 1
        return outcome, requests

    return execute


def test_pagination_token_pairs_and_completion(run):
    outcome, requests = run(
        TOKEN, page(count=50, total=51), page(51, total=51), page(count=0, total=0), ACCEPTED,
        {"code": 0, "data": {"status": 1}}, SAVED,
    )
    assert outcome == Outcome("saved")
    assert outcome.roots == tuple(f"private-title-{i}" for i in range(1, 52))
    assert [(r.method, r.url.path.removeprefix("/1/clouddrive/")) for r in requests] == [
        ("POST", "share/sharepage/token"), ("GET", "share/sharepage/detail"),
        ("GET", "share/sharepage/detail"), ("GET", "file/sort"), ("POST", "share/sharepage/save"),
        ("GET", "task"), ("GET", "task"),
    ]
    assert json.loads(requests[0].content) == {"pwd_id": SHARE.share_id, "passcode": SHARE.code}
    for index, request in enumerate(requests[1:3], 1):
        assert request.url.params["_page"] == str(index)
        assert request.url.params["stoken"] == TOKEN["data"]["stoken"]
        assert request.url.params["pdir_fid"] == "0"
    assert requests[3].url.params["pdir_fid"] == ACCOUNT.destination
    assert json.loads(requests[4].content) == {
        "pwd_id": SHARE.share_id, "stoken": TOKEN["data"]["stoken"], "pdir_fid": "0",
        "scene": "link", "pdir_save_all": False, "to_pdir_fid": ACCOUNT.destination,
        "fid_list": [f"f{i}" for i in range(1, 52)],
        "fid_token_list": [f"token-{i}" for i in range(1, 52)],
    }
    assert [r.url.params["retry_index"] for r in requests[5:]] == ["0", "1"]


def test_root_destination_and_no_passcode(run):
    result, requests = run(TOKEN, page(), page(2), ACCEPTED, SAVED, share=Share("abc"),
                           account=Account(ACCOUNT.credential, "0"))
    assert result == Outcome("saved")
    assert json.loads(requests[0].content)["passcode"] == ""
    assert json.loads(requests[3].content)["to_pdir_fid"] == "0"


@pytest.mark.parametrize(("share", "account", "reason"), [
    (Share("../bad"), ACCOUNT, "invalid"),
    (Share("abc", "a\nb"), ACCOUNT, "code"),
    (SHARE, Account("session=x\nBad: y", "0"), "auth"),
    (SHARE, Account(ACCOUNT.credential, "tmp/path"), "destination"),
])
def test_invalid_input_makes_no_requests(run, share, account, reason):
    assert run(share=share, account=account) == (Outcome("failed", reason), [])


@pytest.mark.parametrize(("responses", "reason"), [
    ([{"code": 41008, "message": "private-code"}], "code"),
    ([{"code": 24001}], "expired"),
    ([{"code": 20002}], "auth"),
    ([httpx2.Response(403)], "blocked"),
    ([httpx2.Response(302, headers={"location": "https://unexpected.test"})], "service"),
    ([httpx2.ReadTimeout("private-error")], "network"),
    ([TOKEN, page(count=0, total=0)], "empty"),
    ([TOKEN, page(total=501)], "limit"),
    ([TOKEN, page(total=2), page(total=2)], "service"),
    ([TOKEN, page(total=2), page(start=2, total=3)], "service"),
    ([TOKEN, page(total=2), page(count=0, total=2)], "service"),
    ([TOKEN, {"code": 0, "metadata": {"_total": 1}, "data": {"list": [{"fid": "a"}]}}], "service"),
    ([TOKEN, page(), page()], "conflict"),
    ([TOKEN, page(), page(2, total=2), page(1, total=2)], "conflict"),
    ([TOKEN, page(), page(2, total=501)], "limit"),
])
def test_never_save_unverified_or_partial_listing(run, responses, reason):
    result, requests = run(*responses)
    assert result == Outcome("failed", reason)
    assert not any(r.url.path.endswith("/save") for r in requests)


@pytest.mark.parametrize(("reply", "expected"), [
    (httpx2.ReadTimeout("private-error"), Outcome("unknown", "network")),
    (httpx2.Response(502), Outcome("unknown", "service")),
    (httpx2.Response(200, text="private-response"), Outcome("unknown", "service")),
    ({"code": 0, "data": {}}, Outcome("unknown", "service")),
    ({"code": 40001, "message": "capacity limit"}, Outcome("failed", "limit")),
    ({"code": 40002, "message": "同名文件已存在"}, Outcome("failed", "conflict")),
    (httpx2.Response(401), Outcome("failed", "auth")),
])
def test_never_retry_a_write(run, reply, expected):
    result, requests = run(TOKEN, page(), page(2), reply)
    assert result == expected and len(requests) == 4


@pytest.mark.parametrize(("responses", "expected"), [
    ([{"code": 0, "data": {"status": 0}}] * 6, Outcome("submitted")),
    ([httpx2.ReadTimeout("private-timeout")], Outcome("submitted", "network")),
    ([{"code": 20002}], Outcome("submitted", "auth")),
    ([{"code": 0, "data": {"status": 2, "task_id": "other"}}], Outcome("submitted")),
    ([{"code": 0, "data": {"status": 2, "save_as": {"save_as_top_fids": []}}}],
     Outcome("unknown", "service")),
    ([{"code": 0, "data": {"status": 3, "message": "空间不足"}}], Outcome("failed", "limit")),
])
def test_polling_after_acceptance_and_uncertain_completion(run, responses, expected):
    result, _ = run(TOKEN, page(), page(2), ACCEPTED, *responses)
    assert result == expected


@pytest.mark.parametrize("responses", [
    [{"code": 0, "data": {"status": 1}}] * 6,
    [httpx2.ReadTimeout("private-timeout")],
    [SAVED],
])
def test_completed_or_accepted_share_retains_exact_names(run, responses):
    source = page()
    source["data"]["list"][0]["file_name"] = "Cafe\u0301 周末 #1.mkv"
    result, _ = run(TOKEN, source, page(2), ACCEPTED, *responses)
    assert result.roots == ("Cafe\u0301 周末 #1.mkv",)


@pytest.mark.parametrize("ids", [["a"], ["a", "a"]])
def test_partial_or_duplicate_receipts_have_no_names(run, ids):
    reply = {"code": 0, "data": {"status": 2, "save_as": {"save_as_top_fids": ids}}}
    result, _ = run(TOKEN, page(count=2, total=2), page(3), ACCEPTED, reply)
    assert result.status == "unknown" and result.roots == ()


def test_receipt_for_another_task_has_no_names(run):
    reply = {"code": 0, "data": {"status": 2, "task_id": "another"}}
    result, _ = run(TOKEN, page(), page(2), ACCEPTED, reply)
    assert result.status == "submitted" and result.roots == ()
