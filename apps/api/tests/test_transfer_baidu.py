import asyncio
from urllib.parse import parse_qs

import httpx2
import pytest

from app.transfer_baidu import transfer
from app.transfer_types import Account, Outcome, Share


ACCOUNT = Account("BDUSS=test-session; BDCLND=stale; STOKEN=test-login", "/家庭影视/周末")
SHARE = Share("1aBc_d-E")
AUTH = {"errno": 0, "result": {"bdstoken": "test-auth"}}
PAGE = '<script>locals.mset({"share_uk":"777","uk":"888","shareid":999,"loginstate":1});</script>'
LIST = {"errno": 0, "list": [{"fs_id": "1234567890123456789", "isdir": 1}]}
SAVED = {"path": ACCOUNT.destination + "/影片", "fsid": 55}


def run(*replies, share=SHARE, account=ACCOUNT):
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
            return await transfer(client, share, account)

    outcome = asyncio.run(invoke())
    if outcome.status not in ("saved", "submitted"):
        assert outcome.roots == ()
    assert len(requests) == len(replies)
    return outcome, requests


def test_protected_share_enumerates_all_roots_then_writes_once():
    verified = {"errno": 0, "randsk": "new%2Fticket%3D"}
    page_two = {"errno": 0, "list": [{"fs_id": 12, "isdir": 0}], "has_more": 0}
    second = {"path": ACCOUNT.destination + "/花絮", "fsid": 56}
    outcome, requests = run(AUTH, verified, PAGE, {**LIST, "has_more": 1}, page_two,
                            {"errno": 0, "info": [SAVED, second]}, share=Share(SHARE.share_id, "p4sS"))
    assert outcome == Outcome("saved")
    assert outcome.roots == ("影片", "花絮")
    assert "花絮" not in repr(outcome)
    assert [r.url.path for r in requests] == [
        "/api/gettemplatevariable", "/share/verify", "/s/1aBc_d-E",
        "/share/list", "/share/list", "/share/transfer",
    ]
    assert all("p4sS" not in str(r.url) and "test-login" in r.headers["Cookie"] for r in requests)
    assert requests[1].url.params["surl"] == "aBc_d-E"
    assert parse_qs(requests[1].content.decode())["pwd"] == ["p4sS"]
    assert all("BDCLND=new%2Fticket%3D" in r.headers["Cookie"] for r in requests[2:])
    assert [r.url.params["page"] for r in requests[3:5]] == ["1", "2"]
    post = requests[-1]
    assert post.method == "POST" and post.url.params["ondup"] == "fail"
    assert post.url.params["shareid"] == "999" and post.url.params["from"] == "777"
    assert post.url.params["bdstoken"] == "test-auth"
    assert parse_qs(post.content.decode()) == {"fsidlist": ["[1234567890123456789,12]"], "path": [ACCOUNT.destination]}


@pytest.mark.parametrize(("reply", "expected"), [
    ({"errno": 0, "info": [SAVED]}, Outcome("saved")),
    ({"errno": 0, "task_id": 99, "info": [SAVED]}, Outcome("submitted")),
    ({"errno": 0}, Outcome("submitted")),
    ({"errno": 0, "info": [{"path": SAVED["path"]}]}, Outcome("submitted")),
    ({"errno": 0, "info": [{"path": "/其他目录/影片", "fsid": 65}]}, Outcome("unknown", "service")),
    ({"errno": 12, "info": [{"errno": -30}]}, Outcome("failed", "conflict")),
    ({"errno": 12, "target_file_nums": 502, "target_file_nums_limit": 500}, Outcome("failed", "limit")),
    ({"errno": -6}, Outcome("failed", "auth")),
    ({"errno": 8001}, Outcome("failed", "blocked")),
    ({"errno": True}, Outcome("unknown", "service")),
    ({"errno": 0, "info": [SAVED, SAVED]}, Outcome("unknown", "service")),
    (httpx2.ReadTimeout("test-session"), Outcome("unknown", "network")),
    (httpx2.Response(502, text="test-session"), Outcome("unknown", "service")),
    ("invalid JSON", Outcome("unknown", "service")),
])
def test_public_share_outcomes_no_write_retries(reply, expected):
    outcome, requests = run(AUTH, PAGE, LIST, reply)
    assert outcome == expected
    assert [r.url.path for r in requests if r.method == "POST"] == ["/share/transfer"]


def test_do_not_offer_retry_after_partial_save():
    listing = {"errno": 0, "list": [{"fs_id": 1}, {"fs_id": 2}], "total": 2}
    mixed = {"errno": 12, "info": [SAVED, {"errno": -30}]}
    assert run(AUTH, PAGE, listing, mixed)[0] == Outcome("unknown", "service")


@pytest.mark.parametrize(("replies", "reason"), [
    ([httpx2.ReadTimeout("test-session")], "network"),
    ([{"errno": 0, "result": {}}], "auth"),
    ([AUTH, httpx2.Response(302, headers={"Location": "https://example.invalid"})], "service"),
    ([AUTH, httpx2.Response(302, headers={"Location": "/share/init?surl=example"})], "code"),
    ([AUTH, '<div class="platform-non-found"></div>'], "expired"),
    ([AUTH, "invalid HTML"], "service"),
    ([AUTH, PAGE, {"errno": 0, "list": []}], "empty"),
    ([AUTH, PAGE, {"errno": 0, "list": [{"fs_id": 5}, {}]}], "service"),
    ([AUTH, PAGE, {**LIST, "has_more": 1}, LIST], "service"),
    ([AUTH, PAGE, {**LIST, "has_more": 1}, {"errno": 0, "list": []}], "service"),
    ([AUTH, PAGE, {**LIST, "has_more": 0, "total": 3}], "service"),
    ([AUTH, PAGE, {**LIST, "total": 1001}], "limit"),
    ([AUTH, PAGE, {**LIST, "has_more": 1}, httpx2.Response(406)], "blocked"),
])
def test_preflight_errors_never_save_partial_contents(replies, reason):
    outcome, requests = run(*replies)
    assert outcome == Outcome("failed", reason)
    assert all(r.method == "GET" for r in requests)


@pytest.mark.parametrize(("reply", "reason"), [
    ({"errno": -9}, "code"),
    ({"errno": -62, "vcode_img": "https://example.invalid"}, "blocked"),
    ({"errno": 0, "randsk": "ticket; BDUSS=poison"}, "service"),
])
def test_invalid_code_or_challenge_stops(reply, reason):
    assert run(AUTH, reply, share=Share(SHARE.share_id, "1234"))[0] == Outcome("failed", reason)


def test_reject_bad_input_before_contact():
    for path in ("relative", "", "/../dir", "//invalid", "/x\\z", "/\n"):
        assert run(account=Account(ACCOUNT.credential, path))[0] == Outcome("failed", "destination")
    assert run(account=Account("BDUSS=bad\nX-Test: header", "/"))[0] == Outcome("failed", "auth")
    assert run(share=Share("1../file"))[0] == Outcome("failed", "invalid")
    assert run(share=Share(SHARE.share_id, "bad"))[0] == Outcome("failed", "code")


def test_async_uses_complete_share_names_if_no_receipt_paths():
    first = {"errno": 0, "list": [{"fs_id": 1, "server_filename": "影片"}], "has_more": 1}
    second = {"errno": 0, "list": [{"fs_id": 2, "server_filename": "花絮.mp4"}], "has_more": 0}
    outcome, _ = run(AUTH, PAGE, first, second, {"errno": 0, "task_id": 123})
    assert outcome.status == "submitted" and outcome.roots == ("影片", "花絮.mp4")


def test_destination_names_override_preflight_even_for_unconfirmed_receipt():
    listing = {"errno": 0, "list": [{"fs_id": 1, "server_filename": "原始名称"}]}
    confirmed, _ = run(AUTH, PAGE, listing, {"errno": 0, "info": [SAVED]})
    pending, _ = run(AUTH, PAGE, listing, {"errno": 0, "info": [{"path": SAVED["path"]}]})
    assert confirmed.status == "saved" and confirmed.roots == ("影片",)
    assert pending.status == "submitted" and pending.roots == ("影片",)


@pytest.mark.parametrize("name", [None, "", "..", "子/目录", r"a\b", "%2e%2e", "a\nb", "FILE.mkv"])
def test_never_forward_incomplete_ambiguous_or_unsafe_fallback(name):
    listing = {"errno": 0, "list": [{"fs_id": 1, "server_filename": "file.mkv"},
                                     {"fs_id": 2, "server_filename": name}]}
    outcome, _ = run(AUTH, PAGE, listing, {"errno": 0})
    assert outcome.status == "submitted" and outcome.roots == ()


@pytest.mark.parametrize("info", [
    [SAVED],
    [SAVED, {"path": ACCOUNT.destination + "/../非法"}],
    [{"path": SAVED["path"]}, {"path": "/其他目录/非法"}],
    [SAVED, {"path": ACCOUNT.destination + "/影片", "fsid": 98}],
    [SAVED, {"errno": -30}],
])
def test_invalid_receipt_never_falls_back_to_preflight(info):
    listing = {"errno": 0, "list": [{"fs_id": 1, "server_filename": "影片"},
                                     {"fs_id": 2, "server_filename": "花絮"}]}
    outcome, _ = run(AUTH, PAGE, listing, {"errno": 0, "task_id": 123, "info": info})
    assert outcome.roots == ()
