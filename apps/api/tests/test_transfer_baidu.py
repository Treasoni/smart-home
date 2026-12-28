import asyncio
from urllib.parse import parse_qs

import httpx2
import pytest

from app import transfer_baidu as pan
from app.transfer_types import Account, Outcome, Share


ACCOUNT = Account("BDUSS=test-session; BDCLND=stale; STOKEN=test-login", "/家庭影视/周末")
SHARE = Share("1aBc_d-E")
AUTH = {"errno": 0, "result": {"bdstoken": "test-auth"}}
PAGE = '<script>locals.mset({"share_uk":"777","uk":"888","shareid":999,"loginstate":1});</script>'
LIST = {"errno": 0, "list": [{"fs_id": "1234567890123456789", "isdir": 1}]}
SAVED = {"path": ACCOUNT.destination + "/影片", "fsid": 55}


def run(*replies, share=SHARE):
    requests = []

    def respond(request):
        assert request.url.scheme == "https" and request.url.host == "pan.baidu.com"
        assert "test-session" not in str(request.url)
        assert "stale" not in request.headers["Cookie"]
        reply = replies[len(requests)]
        requests.append(request)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            return httpx2.Response(200, text=reply)
        return reply if isinstance(reply, httpx2.Response) else httpx2.Response(200, json=reply)

    async def invoke():
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond), trust_env=False,
                                     follow_redirects=False, headers={"Accept-Encoding": "identity"}) as client:
            headers = {"Cookie": pan._session(ACCOUNT.credential)}
            token, identity, owner = await pan._metadata(client, share, headers)
            assert (token, identity, owner) == ("test-auth", 999, 777)
            return await pan._listing(client, headers, token, share=share)

    return asyncio.run(invoke()), requests


def test_protected_share_enumerates_all_roots():
    verified = {"errno": 0, "randsk": "new%2Fticket%3D"}
    page_two = {"errno": 0, "list": [{"fs_id": 12, "isdir": 0}], "has_more": 0}
    rows, requests = run(AUTH, verified, PAGE, {**LIST, "has_more": 1}, page_two, share=Share(SHARE.share_id, "p4sS"))
    assert [row["fs_id"] for row in rows] == ["1234567890123456789", 12]
    assert [r.url.path for r in requests] == [
        "/api/gettemplatevariable", "/share/verify", "/s/1aBc_d-E",
        "/share/list", "/share/list",
    ]
    assert all("p4sS" not in str(r.url) and "test-login" in r.headers["Cookie"] for r in requests)
    assert requests[1].url.params["surl"] == "aBc_d-E"
    assert parse_qs(requests[1].content.decode())["pwd"] == ["p4sS"]
    assert all("BDCLND=new%2Fticket%3D" in r.headers["Cookie"] for r in requests[2:])
    assert [r.url.params["page"] for r in requests[3:5]] == ["1", "2"]


@pytest.mark.parametrize("replies", [
    [{**LIST, "has_more": 1}, LIST], [{**LIST, "has_more": 1}, {"errno": 0, "list": []}],
    [{**LIST, "total": 2, "has_more": 0}], [{**LIST, "total": 0}], [{**LIST, "list": [{"fs_id": True}]}],
])
def test_duplicate_partial_or_unsafe_listing_stops(replies):
    with pytest.raises(ValueError):
        run(AUTH, PAGE, *replies)


@pytest.mark.parametrize("payload, reason", [
    ({"errno": -6}, "auth"), ({"errno": 8001}, "blocked"), ({"errno": -9}, "code"),
    ({"errno": -12}, "expired"), ({"errno": -10}, "limit"),
])
def test_declined_verification(payload, reason):
    with pytest.raises(pan._Refused) as error:
        run(AUTH, payload, share=Share(SHARE.share_id, "p4sS"))
    assert error.value.reason == reason


@pytest.mark.parametrize(("reply", "expected"), [
    ({"errno": 0, "info": [SAVED]}, Outcome("saved")),
    ({"errno": 0, "task_id": 99, "info": [SAVED]}, Outcome("submitted")),
    ({"errno": 0, "info": [{"path": SAVED["path"]}]}, Outcome("submitted")),
    ({"errno": 0, "info": [{"path": "/其他目录/影片", "fsid": 65}]}, Outcome("unknown", "service")),
    ({"errno": 12, "info": [{"errno": -30}]}, Outcome("failed", "conflict")),
    ({"errno": 0, "info": [SAVED, SAVED]}, Outcome("unknown", "service")),
])
def test_destination_names_override_preflight_even_for_unconfirmed_receipt(reply, expected):
    receipt = pan._outcome(reply, ACCOUNT.destination, 1, ("原始名称",))
    assert receipt == expected
    assert receipt.roots == (("影片",) if expected.status in ("saved", "submitted") else ())


@pytest.mark.parametrize("info", [
    [SAVED],
    [SAVED, {"path": ACCOUNT.destination + "/../非法"}],
    [{"path": SAVED["path"]}, {"path": "/其他目录/非法"}],
    [SAVED, {"path": ACCOUNT.destination + "/影片", "fsid": 98}],
    [SAVED, {"errno": -30}],
])
def test_invalid_receipt_never_falls_back_to_preflight(info):
    outcome = pan._outcome({"errno": 0, "task_id": 123, "info": info}, ACCOUNT.destination, 2, ("影片", "花絮"))
    assert outcome.roots == ()
