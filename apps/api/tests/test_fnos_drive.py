"""Drive behavior under provider-shaped responses, without credentials or network calls."""
import asyncio
import json
import logging
from dataclasses import asdict, replace
from urllib.parse import parse_qs

import httpx2
import pytest

from app import fnos_drive as drive
from app.transfer_types import Account, Outcome, Share


DRIVES = {
    "115": ("webapi.115.com", Account("session=private-test", "73"), "/share/receive"),
    "quark": ("drive-pc.quark.cn", Account("session=private-test", "a" * 32), "/share/sharepage/save"),
    "baidu": ("pan.baidu.com", Account("BDUSS=private-test; BDCLND=old-session", "/接收"), "/share/transfer"),
}
SHARE = Share("1test-share", "X5Yz")
TARGET = drive.File("42", "剧集.S02E13.mkv", 9876, "第二季/剧集.S02E13.mkv", "abc")
OTHER = drive.File("35", "剧集.S01E13.mkv", 1000, "剧集.S01E13.mkv")
FOLDER = drive.File("41", "第二季", 0, "第二季")
NOTE = drive.File("43", "说明.txt", 10, "第二季/说明.txt")


class DriveAPI:
    """Serve a collection with two episodes, a non-video and a nested directory."""
    def __init__(self, key):
        self.key = key
        self.host, self.account, self.endpoint = DRIVES[key]
        self.requests = []
        self.writes = []
        self.folders = {"": [OTHER, FOLDER], "41": [TARGET, NOTE]}
        self.destination = []
        self.failed_response = None
        self.read_error = False
        self.tokens = 0

    def client(self):
        return httpx2.AsyncClient(transport=httpx2.MockTransport(self.handle), follow_redirects=False)

    def handle(self, req):
        assert req.url.host == self.host and req.url.scheme == "https"
        assert "private-test" in req.headers["Cookie"] and "old-session" not in req.headers["Cookie"]
        assert "private-test" not in str(req.url)
        if self.key == "baidu":
            assert req.headers["User-Agent"].startswith("Mozilla/5.0")
            assert req.headers["X-Requested-With"] == "XMLHttpRequest"
        self.requests.append(req)
        if req.url.path.endswith(self.endpoint):
            self.writes.append(req)
            if isinstance(self.failed_response, Exception):
                raise self.failed_response
            if self.failed_response is not None:
                return self.failed_response
        if self.read_error:
            return httpx2.Response(401)
        response = {"quark": self.quark, "115": self.pan, "baidu": self.baidu}[self.key](req)
        return httpx2.Response(200, text=response) if isinstance(response, str) else httpx2.Response(200, json=response)

    def pan(self, req):
        path, params = req.url.path, req.url.params
        if path == "/share/receive":
            assert parse_qs(req.content.decode()) == {"file_id": ["42"], "cid": ["73"],
                                                       "share_code": [SHARE.share_id], "receive_code": [SHARE.code]}
            return {"state": True}
        is_share = path == "/share/snap"
        if is_share:
            assert params["receive_code"] == SHARE.code
            files = self.folders["" if params["cid"] == "0" else params["cid"]]
        else:
            assert path == "/files" and params["cid"] == self.account.destination
            files = self.destination
        items = [{"cid": f.id, "n": f.name} if f == FOLDER
                 else {"fid": f.id, "n": f.name, "s": str(f.size), "sha": f.digest.upper()} for f in files]
        if is_share:
            return {"state": True, "data": {"count": len(items), "list": items}}
        return {"state": True, "cid": self.account.destination, "count": len(items), "data": items}

    def quark(self, req):
        path, params = req.url.path.removeprefix("/1/clouddrive"), req.url.params
        if path == "/share/sharepage/token":
            assert json.loads(req.content) == {"pwd_id": SHARE.share_id, "passcode": SHARE.code}
            self.tokens += 1
            return {"code": 0, "data": {"stoken": f"private-token-{self.tokens}"}}
        if path == self.endpoint:
            assert json.loads(req.content) == {
                "pwd_id": SHARE.share_id, "stoken": f"private-token-{self.tokens}",
                "pdir_fid": "41" if FOLDER in self.folders[""] else "0",
                "scene": "link", "pdir_save_all": False, "fid_list": ["42"],
                "fid_token_list": [f"private-file-42-{self.tokens}"], "to_pdir_fid": self.account.destination,
            }
            return {"code": 0, "data": {"task_id": "private-task"}}
        parent = params["pdir_fid"]
        if path == "/share/sharepage/detail":
            assert params["stoken"] == f"private-token-{self.tokens}"
            files = self.folders["" if parent == "0" else parent]
        else:
            assert path == "/file/sort" and parent == self.account.destination
            files = self.destination
        rows = [{"fid": f.id, "file_name": f.name, "dir": f == FOLDER, "file_type": int(f != FOLDER),
                 "size": f.size, "md5": f.digest, "pdir_fid": parent,
                 "share_fid_token": f"private-file-{f.id}-{self.tokens}"} for f in files]
        return {"code": 0, "data": {"list": rows}, "metadata": {"_total": len(rows)}}

    def baidu(self, req):
        path, params = req.url.path, req.url.params
        if path == "/api/gettemplatevariable":
            return {"errno": 0, "result": {"bdstoken": "private-auth"}}
        if path == "/share/verify":
            assert parse_qs(req.content.decode())["pwd"] == [SHARE.code]
            return {"errno": 0, "randsk": "new-ticket"}
        if path == "/s/" + SHARE.share_id:
            assert "BDCLND=new-ticket" in req.headers["Cookie"]
            return 'locals.mset({"share_uk":"72","shareid":912,"loginstate":1});'
        assert params["bdstoken"] == "private-auth"
        if path == self.endpoint:
            assert params["ondup"] == "fail"
            assert parse_qs(req.content.decode()) == {"fsidlist": ["[42]"], "path": [self.account.destination]}
            return {"errno": 0, "task_id": 789}
        if path == "/share/list":
            assert params["shorturl"] == SHARE.share_id[1:]
            parent = params.get("dir", "")
            assert parent in ("", "/合集/第二季") and params["root"] == str(int(not parent))
            files = self.folders["41" if parent else ""]
            parent = parent or "/合集"
        else:
            assert path == "/api/list" and params["dir"] == self.account.destination
            files, parent = self.destination, self.account.destination
        return {"errno": 0, "list": [{"fs_id": int(f.id), "server_filename": f.name, "isdir": int(f == FOLDER),
                                       "path": parent + "/" + f.name, "size": f.size, "md5": f.digest} for f in files]}


@pytest.fixture(params=DRIVES)
def api(request, monkeypatch):
    instance = DriveAPI(request.param)
    monkeypatch.setattr(drive, "_client", instance.client)
    return instance


def test_authorized_one_file_then_separate_read_only_arrival(api, caplog):
    caplog.set_level(logging.DEBUG)
    assert drive.validate(api.key, api.account)
    assert asyncio.run(drive.inspect(api.key, SHARE, api.account)) == [OTHER, TARGET]
    assert not api.writes
    selected = drive.File(**json.loads(json.dumps(asdict(TARGET))))
    result = asyncio.run(drive.save(api.key, SHARE, api.account, selected))
    assert result.status == "submitted" and result.roots == (TARGET.name,)
    assert len(api.writes) == 1
    if api.key == "quark":
        assert api.tokens == 2
    checked = len(api.requests)
    assert not asyncio.run(drive.arrived(api.key, api.account, selected))
    for wrong in (replace(TARGET, digest="bad"), replace(TARGET, size=0), replace(TARGET, name=TARGET.name.upper())):
        api.destination = [wrong]
        assert not asyncio.run(drive.arrived(api.key, api.account, selected))
    api.destination = [replace(TARGET, id="499")]
    assert asyncio.run(drive.arrived(api.key, api.account, selected))
    assert all(req.method == "GET" and "/share/" not in req.url.path for req in api.requests[checked:])
    assert SHARE.code not in caplog.text and "private-" not in caplog.text
    assert TARGET.name not in repr(selected)


def test_single_root_video_ignores_zero_bytes_and_non_video(api):
    root_video = replace(TARGET, path=TARGET.name)
    api.folders[""] = [replace(OTHER, size=0), root_video, NOTE]
    assert asyncio.run(drive.inspect(api.key, SHARE, api.account)) == [root_video]
    assert asyncio.run(drive.save(api.key, SHARE, api.account, root_video)).status == "submitted"
    assert len(api.writes) == 1


def test_empty_only_rejects_unrelated_destination_file(api):
    api.destination = [OTHER]
    assert asyncio.run(drive.save(api.key, SHARE, api.account, TARGET, empty_only=True)) == Outcome("failed", "conflict")
    assert not api.writes


def test_replaced_destination_never_receives_a_file(api):
    async def moved():
        assert api.requests
        return "other"

    assert asyncio.run(drive.save(api.key, SHARE, api.account, TARGET,
                                  verify_destination=moved)) == Outcome("failed", "conflict")
    assert not api.writes


def test_duplicate_names_do_not_confirm_arrival(api):
    api.destination = [TARGET, replace(TARGET, id="345", name=TARGET.name.upper())]
    assert not asyncio.run(drive.arrived(api.key, api.account, TARGET))
    assert not api.writes


def test_cannot_save_directory_or_non_video_even_with_a_valid_identifier(api):
    for unsupported in (FOLDER, NOTE):
        assert asyncio.run(drive.save(api.key, SHARE, api.account, unsupported)) == Outcome("failed", "invalid")
    assert not api.writes


@pytest.mark.parametrize("changes", [{"id": "12"}, {"name": "另一个文件.mkv"}, {"size": 20}, {"digest": "def"}])
def test_changed_source_never_saved(api, changes):
    assert TARGET in asyncio.run(drive.inspect(api.key, SHARE, api.account))
    api.folders["41"][0] = replace(TARGET, **changes)
    assert asyncio.run(drive.save(api.key, SHARE, api.account, TARGET)) == Outcome("failed", "invalid")
    assert not api.writes


def test_conflict_between_preview_and_save(api):
    assert TARGET in asyncio.run(drive.inspect(api.key, SHARE, api.account))
    api.destination = [replace(TARGET, name=TARGET.name.upper())]
    assert asyncio.run(drive.save(api.key, SHARE, api.account, TARGET)) == Outcome("failed", "conflict")
    assert asyncio.run(drive.inspect(api.key, SHARE, api.account)) == [OTHER]
    assert not api.writes


@pytest.mark.parametrize("permitted", [True, False])
def test_write_guard_runs_once_after_read_checks_and_before_dispatch(api, permitted):
    calls = []

    def authorize():
        assert not api.writes
        assert api.requests[-1].url.path.endswith(("/files", "/file/sort", "/api/list"))
        calls.append(len(api.requests))
        return permitted

    outcome = asyncio.run(drive.save(api.key, SHARE, api.account, TARGET, before_write=authorize))
    assert calls == [len(api.requests) - int(permitted)]
    assert len(api.writes) == int(permitted)
    assert outcome == (Outcome("submitted") if permitted else Outcome("failed", "invalid"))


@pytest.mark.parametrize("error", [httpx2.ReadTimeout("private-test"), httpx2.Response(503),
                                   httpx2.Response(302, headers={"location": "https://invalid.test"}),
                                   httpx2.Response(200, json={})])
def test_interrupted_write_stays_unknown_without_replay(api, error):
    api.failed_response = error
    outcome = asyncio.run(drive.save(api.key, SHARE, api.account, TARGET))
    assert outcome.status == "unknown" and "private-test" not in repr(outcome)
    assert len(api.writes) == 1 and api.requests[-1] == api.writes[0]


def test_preflight_auth_failure_never_writes(api):
    api.read_error = True
    with pytest.raises(drive.DriveError, match="auth"):
        asyncio.run(drive.inspect(api.key, SHARE, api.account))
    assert asyncio.run(drive.save(api.key, SHARE, api.account, TARGET)) == Outcome("failed", "auth")
    with pytest.raises(drive.DriveError, match="auth"):
        asyncio.run(drive.arrived(api.key, api.account, TARGET))
    assert not api.writes


def test_invalid_input_never_reaches_network(api):
    for account in (replace(api.account, destination="/" if api.key == "baidu" else "0"),
                    replace(api.account, credential="invalid\rcookie=bad")):
        assert not drive.validate(api.key, account)
        with pytest.raises(drive.DriveError):
            asyncio.run(drive.inspect(api.key, SHARE, account))
    for share in (Share("../file"), Share("1share", "bad&code")):
        with pytest.raises(drive.DriveError):
            asyncio.run(drive.inspect(api.key, share, api.account))
    assert not api.requests


def test_incomplete_collection_does_not_produce_partial_offer(api, monkeypatch):
    monkeypatch.setattr(drive, "SHARE_MAX_ITEMS", 2)
    with pytest.raises(drive.DriveError, match="limit"):
        asyncio.run(drive.inspect(api.key, SHARE, api.account))
    assert asyncio.run(drive.save(api.key, SHARE, api.account, TARGET)) == Outcome("failed", "limit")
    assert not api.writes


@pytest.mark.parametrize("changes", [{"name": "../nested.mkv"}, {"name": "%2fhidden.mp4"}, {"id": OTHER.id}])
def test_unsafe_path_or_duplicate_id_rejected(api, changes):
    api.folders["41"][0] = replace(TARGET, **changes)
    with pytest.raises(drive.DriveError):
        asyncio.run(drive.inspect(api.key, SHARE, api.account))
    assert not api.writes


@pytest.mark.parametrize("dest", ["/", "//媒体", "/..", "/媒体/", "/%2E%2E", "/媒体\\其他", "/媒体/\n"])
def test_baidu_destination_is_a_safe_non_root_folder(dest):
    assert not drive.validate("baidu", Account("BDUSS=value", dest))


def test_check_share_does_not_query_personal_destination(api):
    assert asyncio.run(drive.shared_files(api.key, SHARE, api.account)) == [OTHER, TARGET]
    assert not api.writes
    assert all(req.url.path not in ("/files", "/api/list", "/1/clouddrive/file/sort") for req in api.requests)


@pytest.mark.parametrize("status,code,reason", [
    (404, 41004, "expired"), (404, 41006, "expired"), (200, 41011, "expired"),
    (404, 41008, "service"), (404, None, "service"), (403, 41031, "blocked"), (401, 41004, "auth"),
])
def test_quark_share_removal_requires_explicit_token_rejection(monkeypatch, status, code, reason):
    def handle(req):
        assert req.url.path.endswith("/share/sharepage/token")
        return httpx2.Response(status, json={"status": status, "code": code}) if code else httpx2.Response(404)

    monkeypatch.setattr(drive, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(handle)))
    with pytest.raises(drive.DriveError) as error:
        asyncio.run(drive.shared_files("quark", SHARE, DRIVES["quark"][1]))
    assert error.value.reason == reason



@pytest.mark.parametrize("nested,reason", [(True, "service"), (False, "expired")])
def test_quark_token_succeeds_but_root_or_child_is_missing(monkeypatch, nested, reason):
    api = DriveAPI("quark")

    def handle(req):
        if req.url.params.get("pdir_fid") == ("41" if nested else "0"):
            return httpx2.Response(404, json={"status": 404, "code": 41004, "message": "文件不存在"})
        return api.handle(req)

    monkeypatch.setattr(drive, "_client", lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(handle)))
    with pytest.raises(drive.DriveError) as error:
        asyncio.run(drive.shared_files("quark", SHARE, api.account))
    assert error.value.reason == reason
    assert api.tokens == 1 and not api.writes
