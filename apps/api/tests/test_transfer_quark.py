import asyncio

import httpx2
import pytest

from app import transfer_quark
from app.transfer_types import Outcome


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

    def execute(*replies, poll=False):
        requests = []
        queue = list(replies)

        def handler(req):
            assert req.url.scheme == "https" and req.url.host == "drive-pc.quark.cn"
            assert req.method == "GET"
            assert req.url.params["pr"] == "ucpro" and req.url.params["fr"] == "pc"
            requests.append(req)
            return httpx2.Response(200, json=queue.pop(0))

        async def invoke():
            async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler), trust_env=False) as client:
                if poll:
                    return await transfer_quark._poll(client, "private-task", 2, ("file", "folder"))
                return await transfer_quark._listing(client, "/share/sharepage/detail", {"pdir_fid": "0"})

        result = asyncio.run(invoke())
        assert not queue
        return result, requests

    return execute


def test_paginated_share_keeps_id_and_token_paired(run):
    files, requests = run(page(count=50, total=51), page(start=51, total=51))
    assert [r.url.params["_page"] for r in requests] == ["1", "2"]
    assert len(files) == 51
    assert files["f1"]["share_fid_token"] == "token-1"
    assert files["f51"]["share_fid_token"] == "token-51"


@pytest.mark.parametrize("replies", [
    [page(total=2), page(total=2)], [page(total=2), page(start=2, total=3)],
    [page(total=2), page(count=0, total=2)], [page(count=51, total=51)],
])
def test_duplicate_or_partial_listing_rejected(run, replies):
    with pytest.raises(ValueError):
        run(*replies)


@pytest.mark.parametrize("response,reason", [
    ({"code": 20002}, "auth"), ({"code": 41007}, "code"), ({"code": 41012}, "expired"),
    ({"code": 41010}, "blocked"), (page(total=501), "limit"),
])
def test_refused_or_oversized_share(run, response, reason):
    with pytest.raises(transfer_quark._Rejected) as error:
        run(response)
    assert error.value.reason == reason


@pytest.mark.parametrize("reply, expected", [
    ({"status": 2, "task_id": "other"}, Outcome("submitted")),
    ({"status": 2, "save_as": {"save_as_top_fids": []}}, Outcome("unknown", "service")),
    ({"status": 2, "save_as": {"save_as_top_fids": ["a"]}}, Outcome("unknown", "service")),
    ({"status": 2, "save_as": {"save_as_top_fids": ["a", "a"]}}, Outcome("unknown", "service")),
    ({"status": 3, "message": "空间不足"}, Outcome("failed", "limit")),
    ({"status": 2, "save_as": {"save_as_top_fids": ["a", "b"]}}, Outcome("saved")),
])
def test_poll_releases_names_only_for_matching_receipt(run, reply, expected):
    result, requests = run({"code": 0, "data": {"status": 1}}, {"code": 0, "data": reply}, poll=True)
    assert result == expected
    assert result.roots == (("file", "folder") if expected.status == "saved" else ())
    assert [r.url.params["retry_index"] for r in requests] == ["0", "1"]
    assert all(r.url.params["task_id"] == "private-task" for r in requests)
