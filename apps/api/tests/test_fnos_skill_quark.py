"""All Quark traffic terminates at a local HTTP double."""
import asyncio
import json
import logging
from dataclasses import replace

import httpx2
import pytest

from app import fnos_skill_quark as adapter
from app.fnos_skill_types import Entry, SkillError

AUTH = {"cookie": "__uid=local-test; __puus=private-auth"}
PARENT, FOLDER, ORIGINAL, SAVED = (char * 32 for char in "abcd")
VIDEO = Entry(ORIGINAL, "片名 (2025).mkv", False, 123)
DIRECTORY = Entry(FOLDER, "片名 (2025)", True)


def page(parent, entries, total=None):
    rows = [{"fid": row.id, "pdir_fid": parent, "file_name": row.name, "dir": row.folder,
             "file_type": int(not row.folder), "size": row.size} for row in entries]
    return {"metadata": {"_total": len(rows) if total is None else total}, "data": {"list": rows}}


@pytest.fixture
def server(monkeypatch):
    calls, responses = [], []

    def handle(request):
        assert request.url.scheme == "https" and request.url.host == "drive-pc.quark.cn"
        assert request.headers["Cookie"] == AUTH["cookie"] and "private-auth" not in str(request.url)
        path = request.url.path.removeprefix("/1/clouddrive")
        assert (request.method, path) in {("GET", "/file/sort"), ("POST", "/file"),
                                           ("POST", "/file/copy"), ("GET", "/task")}
        calls.append((path, json.loads(request.content) if request.content else dict(request.url.params)))
        reply = responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx2.Response):
            return reply
        return httpx2.Response(200, json={"status": 200, "code": 0, **reply})

    monkeypatch.setattr(adapter.fnos_drive, "_client",
                        lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(handle)))
    return calls, responses


def call(method, *args, drive="quark", auth=AUTH):
    return asyncio.run(method(drive, auth, *args))


def test_browse_root_all_pages(server):
    calls, replies = server
    batch = [Entry(str(i), str(i), True) for i in range(1, 51)]
    replies.extend([page("0", batch, 51), page("0", [VIDEO], 51)])
    assert call(adapter.listing, "0") == batch + [VIDEO]
    assert [req["_page"] for _, req in calls] == ["1", "2"]
    assert all(req["pdir_fid"] == "0" and req["_fetch_total"] == "1" for _, req in calls)


@pytest.mark.parametrize("replies", [
    [page(PARENT, [VIDEO])], [page("0", [VIDEO], 501)], [page("0", [VIDEO], 2), page("0", [VIDEO], 2)],
    [page("0", [VIDEO], 2), page("0", [], 2)], [page("0", [VIDEO], 2), page("0", [DIRECTORY], 1)],
    [page("0", [VIDEO, replace(VIDEO, id=SAVED, name=VIDEO.name.upper())])],
    [page("0", [replace(VIDEO, name="../video")])], [page("0", [replace(VIDEO, id="0")])],
    [page("0", [replace(VIDEO, size=-1)])],
    [{"metadata": {"_total": 1}, "data": {"list": [{"file_name": "x", "fid": "x", "pdir_fid": "0",
                                                       "dir": True, "file_type": 1}]}}],
])
def test_corrupt_or_incomplete_pages_are_never_partial_success(server, replies):
    calls, queue = server
    queue.extend(replies)
    with pytest.raises(SkillError):
        call(adapter.listing, "0")
    assert all(path == "/file/sort" for path, _ in calls)


@pytest.mark.parametrize("task", [True, False])
def test_new_directory_and_one_copy_no_move(server, task):
    calls, replies = server
    replies.extend([page(PARENT, []), {"data": {"fid": FOLDER}}, page(PARENT, [DIRECTORY]), page(FOLDER, [])])
    if task:
        replies.extend([{"data": {"task_id": "task"}}, {"data": {"task_id": "task", "status": 2}}])
    else:
        replies.append({"data": {"fid": SAVED}})
    assert call(adapter.mkdir, PARENT, DIRECTORY.name) == FOLDER
    call(adapter.copy, VIDEO, FOLDER, VIDEO.name)
    assert [(path, data) for path, data in calls if path in ("/file", "/file/copy")] == [
        ("/file", {"dir_init_lock": False, "dir_path": "", "file_name": DIRECTORY.name, "pdir_fid": PARENT}),
        ("/file/copy", {"action_type": 1, "exclude_fids": [], "filelist": [ORIGINAL], "to_pdir_fid": FOLDER})]
    assert not replies


@pytest.mark.parametrize("replies", [
    [page(PARENT, [DIRECTORY])],
    [page(PARENT, [VIDEO]), {"data": {"fid": ORIGINAL}}],
    [page(PARENT, []), {"data": {"fid": FOLDER, "pdir_fid": "0"}}],
    [page(PARENT, []), {"data": {"fid": FOLDER}}, page(PARENT, [])],
    [page(PARENT, []), {"data": {"fid": FOLDER}}, page(PARENT, [replace(DIRECTORY, name="other")])],
])
def test_mkdir_requires_confirmed_new_folder(server, replies):
    calls, queue = server
    queue.extend(replies)
    with pytest.raises(SkillError):
        call(adapter.mkdir, PARENT, DIRECTORY.name)
    assert sum(path == "/file" for path, _ in calls) == (len(replies) > 1)


def test_invalid_targets_or_login_never_write(server):
    calls, replies = server
    for operation in [
        adapter.listing("baidu", AUTH, "0"), adapter.listing("quark", {"cookie": "__uid=noauth"}, "0"),
        adapter.listing("quark", AUTH, "../../"), adapter.mkdir("quark", AUTH, "0", DIRECTORY.name),
        adapter.mkdir("quark", AUTH, PARENT, ".."), adapter.copy("quark", AUTH, VIDEO, "0", VIDEO.name),
        adapter.copy("quark", AUTH, DIRECTORY, PARENT, DIRECTORY.name),
        adapter.copy("quark", AUTH, VIDEO, FOLDER, "other.mp4"),
    ]:
        with pytest.raises(SkillError):
            asyncio.run(operation)
    assert not calls
    replies.append(page(FOLDER, [replace(VIDEO, id=SAVED)]))
    with pytest.raises(SkillError, match="已存在"):
        call(adapter.copy, VIDEO, FOLDER, VIDEO.name)
    assert [path for path, _ in calls] == ["/file/sort"]


@pytest.mark.parametrize("reply", [
    {"data": {"fid": ORIGINAL}}, {"data": {"fid": SAVED, "file_name": "other.mkv"}}, {"data": {}},
    {"code": 20002, "message": "private-auth"}, httpx2.ReadTimeout("private-auth"),
    httpx2.Response(302, headers={"Location": "https://other.example", "Set-Cookie": "id=private-auth"}),
])
def test_failed_or_uncertain_copy_no_retries_or_secret_leaks(server, reply, caplog):
    calls, replies = server
    replies.extend([page(FOLDER, []), reply])
    with caplog.at_level(logging.DEBUG), pytest.raises(SkillError) as caught:
        call(adapter.copy, VIDEO, FOLDER, VIDEO.name)
    assert [path for path, _ in calls] == ["/file/sort", "/file/copy"]
    assert "private-auth" not in str(caught.value) + caplog.text
