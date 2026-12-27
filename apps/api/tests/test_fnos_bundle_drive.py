"""Exercise staged operations against isolated 115, Quark and Baidu HTTP doubles."""
import asyncio
import json
import logging
from dataclasses import replace
from urllib.parse import parse_qs

import httpx2
import pytest

from app import fnos_bundle_drive as bundle, fnos_drive as drive
from app.fnos_bundle_drive import Entry
from test_fnos_drive import DRIVES, FOLDER, NOTE, OTHER, SHARE, TARGET, DriveAPI

TASK = "fnos-" + "b" * 32
DIRECTORY = Entry("141", FOLDER.name, 0, folder=True)
VIDEO = Entry("142", TARGET.path, TARGET.size, TARGET.digest)
OTHER_VIDEO = Entry("135", OTHER.name, OTHER.size)
SIDECAR = Entry("143", NOTE.name, NOTE.size)
RENAME = "回声航线.2026.S02E13.mkv"
SOURCE = [Entry("35", OTHER.name, OTHER.size), Entry("41", FOLDER.name, 0, folder=True),
          Entry("42", TARGET.path, TARGET.size, TARGET.digest), Entry("43", NOTE.path, NOTE.size)]


class Stage(DriveAPI):
    def __init__(self, provider):
        super().__init__(provider)
        self.root = {"115": "80", "quark": "b" * 32, "baidu": "/临时"}[provider]
        self.set_task(TASK)
        self.retained_id = VIDEO.id
        self.owned = {self.root: [], self.account.destination: []}
        self.approved = 0

    def set_task(self, name):
        self.temp = self.root + "/" + name if self.key == "baidu" else "81"
        self.nested = self.temp + "/" + FOLDER.name if self.key == "baidu" else "141"
        self.task = Entry("81", name, 0, folder=True)

    def approve(self):
        self.approved += 1
        return True

    def call(self, method, *args, approve=None, **kwargs):
        if method in (bundle.mkdir, bundle.submit, bundle.move, bundle.remove, bundle.rename):
            kwargs["before_write"] = self.approve if approve is None else approve
        return asyncio.run(method(self.key, self.account, *args, **kwargs))

    def shared(self):
        if self.task not in self.owned[self.root]:
            self.owned[self.root].append(self.task)
        self.owned[self.temp] = [OTHER_VIDEO, DIRECTORY]
        self.owned[self.nested] = [replace(VIDEO, path=TARGET.name), SIDECAR]

    def handle(self, req):
        path = req.url.path.removeprefix("/1/clouddrive")
        assert req.url.host == self.host and req.url.scheme == "https"
        assert "private-test" in req.headers["Cookie"]
        if path in ("/files", "/file/sort", "/api/list"):
            parent = req.url.params[{"115": "cid", "quark": "pdir_fid", "baidu": "dir"}[self.key]]
            return self.directory(parent)
        if path in ("/share/verify", "/share/sharepage/token") or req.method == "GET":
            return super().handle(req)
        assert req.method == "POST"
        if self.approved is not None:
            assert self.approved == len(self.writes) + 1
        self.writes.append(path)
        data = json.loads(req.content) if self.key == "quark" else {
            k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        if self.key == "baidu":
            assert req.url.params["bdstoken"] == "private-auth"
        if path in ("/files/add", "/file", "/api/create"):
            if self.key == "115":
                assert data == {"pid": self.root, "cname": self.task.path}
                result = {"state": True, "cid": 81, "cname": self.task.path}
            elif self.key == "quark":
                assert data["pdir_fid"] == self.root and data["file_name"] == self.task.path
                result = {"code": 0, "data": {"fid": "81"}}
            else:
                assert data["isdir"] == "1" and data["path"] == self.temp
                result = {"errno": 0, "path": self.temp, "isdir": 1, "fs_id": 81}
            self.owned[self.root].append(self.task)
            self.owned[self.temp] = []
        elif path == self.endpoint:
            if self.key == "115":
                assert data == {"share_code": SHARE.share_id, "receive_code": SHARE.code,
                                "file_id": "35,41", "cid": self.temp}
                result = {"state": True}
            elif self.key == "quark":
                assert data == {"stoken": f"private-token-{self.tokens}", "pwd_id": SHARE.share_id,
                                "pdir_fid": "0", "scene": "link", "pdir_save_all": False,
                                "fid_list": ["35", "41"], "to_pdir_fid": self.temp,
                                "fid_token_list": [f"private-file-{i}-{self.tokens}" for i in (35, 41)]}
                result = {"code": 0, "data": {"task_id": "temporary"}}
            else:
                assert req.url.params["ondup"] == "fail"
                assert json.loads(data["fsidlist"]) == [35, 41] and data["path"] == self.temp
                result = {"errno": 0, "task_id": 123}
            self.shared()
        else:
            operation = req.url.params["opera"] if self.key == "baidu" else path.rsplit("/", 1)[1]
            if self.key == "baidu":
                assert path == "/api/filemanager" and req.url.params["ondup"] == "fail"
            self.change(operation, data)
            result = {"115": {"state": True}, "quark": {"code": 0, "data": {}}, "baidu": {"errno": 0}}[self.key]
        if self.failed_response:
            raise self.failed_response
        return httpx2.Response(200, json=result)

    def directory(self, parent):
        if self.read_error:
            return httpx2.Response(401)
        rows = self.owned[parent]
        if self.key == "115":
            files = [{"cid": item.id, "n": item.path} if item.folder else {
                "fid": item.id, "n": item.path, "s": item.size, "sha": item.digest} for item in rows]
            data = {"state": True, "cid": parent, "data": files, "count": len(files)}
        elif self.key == "quark":
            files = [{"fid": item.id, "file_name": item.path, "pdir_fid": parent,
                      "size": item.size, "dir": item.folder, "md5": item.digest} for item in rows]
            data = {"code": 0, "metadata": {"_total": len(files)}, "data": {"list": files}}
        else:
            files = [{"fs_id": int(item.id), "server_filename": item.path, "path": parent + "/" + item.path,
                      "size": item.size, "md5": item.digest, "isdir": int(item.folder)} for item in rows]
            data = {"errno": 0, "list": files}
        return httpx2.Response(200, json=data)

    def change(self, operation, data):
        if operation in ("batch_rename", "rename"):
            if self.key == "115":
                assert data == {"files_new_name[142]": RENAME}
            elif self.key == "quark":
                assert data == {"fid": "142", "file_name": RENAME}
            else:
                assert json.loads(data["filelist"]) == [{"path": self.nested + "/" + TARGET.name, "newname": RENAME}]
            self.owned[self.nested][0] = replace(VIDEO, path=RENAME)
        elif operation == "move":
            if self.key == "115":
                assert data == {"fid[0]": "142", "pid": self.account.destination}
            elif self.key == "quark":
                assert data == {"filelist": ["142"], "action_type": 1, "exclude_fids": [],
                                "to_pdir_fid": self.account.destination}
            else:
                assert json.loads(data["filelist"]) == [{"path": self.nested + "/" + RENAME,
                                                         "dest": self.account.destination, "newname": RENAME}]
            self.owned[self.account.destination].append(self.owned[self.nested].pop(0))
        else:
            assert operation == "delete"
            if self.key == "115":
                ids = [data[f"fid[{n}]"] for n in range(len(data))]
            elif self.key == "quark":
                ids = data["filelist"]
                assert data["action_type"] == 1 and data["exclude_fids"] == []
            else:
                ids = json.loads(data["filelist"])
            assert ids and len(ids) == len(set(ids))
            for key in ids:
                matches = [(parent, entry) for parent, rows in self.owned.items() for entry in rows
                           if (parent + "/" + entry.path if self.key == "baidu" else entry.id) == key]
                (parent, entry), = matches
                assert entry.id != self.retained_id and parent != self.account.destination
                self.owned[parent].remove(entry)
                if entry.folder:
                    assert self.owned.pop(parent + "/" + entry.path if self.key == "baidu" else entry.id) == []


@pytest.fixture(params=DRIVES)
def api(request, monkeypatch):
    instance = Stage(request.param)
    monkeypatch.setattr(drive, "_client", instance.client)
    return instance


def test_entire_bundle_one_retained_target_and_empty_task_removal(api, caplog):
    caplog.set_level(logging.DEBUG)
    assert api.call(bundle.manifest, SHARE) == SOURCE
    assert api.call(bundle.mkdir, api.root, TASK) == api.task.id
    assert api.call(bundle.listing, api.root) == [api.task]
    api.call(bundle.submit, SHARE, api.temp, list(reversed(SOURCE)))
    assert api.call(bundle.tree, api.temp) == [OTHER_VIDEO, DIRECTORY, VIDEO, replace(SIDECAR, path=NOTE.path)]
    api.call(bundle.rename, api.temp, VIDEO, RENAME)
    renamed = replace(VIDEO, path=FOLDER.name + "/" + RENAME)
    assert renamed in api.call(bundle.tree, api.temp)
    api.call(bundle.move, api.temp, renamed)
    assert api.call(bundle.listing, api.account.destination) == [replace(VIDEO, path=RENAME)]
    api.call(bundle.remove, api.nested, [SIDECAR])
    api.call(bundle.remove, api.temp, [OTHER_VIDEO], siblings=[DIRECTORY])
    api.call(bundle.remove, api.temp, [DIRECTORY])
    api.call(bundle.remove, api.root, [api.task])
    assert api.call(bundle.listing, api.root) == []
    assert api.call(bundle.listing, api.account.destination) == [replace(VIDEO, path=RENAME)]
    assert len(api.writes) == 8
    assert "private-" not in caplog.text and SHARE.code not in caplog.text and RENAME not in caplog.text


def test_stop_before_any_write_and_lost_ack_not_replayed(api):
    def refused(method, *args):
        with pytest.raises(drive.DriveError):
            api.call(method, *args, approve=lambda: False)
    refused(bundle.mkdir, api.root, TASK)
    api.owned[api.temp] = []
    refused(bundle.submit, SHARE, api.temp, SOURCE)
    api.shared()
    refused(bundle.rename, api.temp, VIDEO, RENAME)
    refused(bundle.move, api.temp, VIDEO)
    api.owned[api.nested] = [SIDECAR]
    refused(bundle.remove, api.nested, [SIDECAR])
    assert api.writes == []
    api.failed_response = httpx2.ReadTimeout("unacknowledged")
    with pytest.raises(drive.DriveError, match="network"):
        api.call(bundle.remove, api.nested, [SIDECAR])
    assert len(api.writes) == 1 and api.call(bundle.listing, api.nested) == []


def test_refuse_overwrite_changed_id_and_unsafe_paths(api):
    api.shared()
    with pytest.raises(drive.DriveError):
        api.call(bundle.mkdir, api.root, TASK)
    for name in ("../foreign.mkv", "other.mp4", NOTE.name, "A%2FB.mkv", "/x.mkv"):
        with pytest.raises(drive.DriveError):
            api.call(bundle.rename, api.temp, VIDEO, name)
    api.owned[api.account.destination].append(replace(VIDEO, id="412", path=TARGET.name.upper()))
    with pytest.raises(drive.DriveError, match="conflict"):
        api.call(bundle.move, api.temp, VIDEO)
    api.owned[api.account.destination].clear()
    for wrong in (replace(VIDEO, id="413"), replace(VIDEO, size=1),
                  replace(VIDEO, digest="aaa"), replace(VIDEO, path="../name.mkv")):
        with pytest.raises(drive.DriveError):
            api.call(bundle.move, api.temp, wrong)
    assert not api.writes and not api.approved


def test_refuse_empty_partial_changed_or_untrusted_manifest(api):
    api.owned[api.temp] = []
    for stale in ([], SOURCE[:-1], [*SOURCE, SOURCE[-1]], SOURCE[:-1] + [replace(SOURCE[-1], size=5)]):
        with pytest.raises(drive.DriveError):
            api.call(bundle.submit, SHARE, api.temp, stale)
    api.owned[api.temp] = [SIDECAR]
    with pytest.raises(drive.DriveError):
        api.call(bundle.submit, SHARE, api.temp, SOURCE)
    for bad in (replace(NOTE, name="../escape"), replace(NOTE, size=0), replace(NOTE, id=OTHER.id),
                replace(NOTE, name=TARGET.name.upper())):
        api.folders["41"] = [TARGET, bad]
        with pytest.raises(drive.DriveError):
            api.call(bundle.manifest, SHARE)
    assert not api.writes and not api.approved


def test_remove_refuses_surprises_in_siblings_and_protected_directories(api):
    api.shared()
    for parent in ("0", "/", "", api.account.destination):
        with pytest.raises(drive.DriveError):
            api.call(bundle.remove, parent, [SIDECAR])
    with pytest.raises(drive.DriveError):
        api.call(bundle.remove, api.root, [api.task])
    with pytest.raises(drive.DriveError):
        api.call(bundle.remove, api.temp, [DIRECTORY], siblings=[OTHER_VIDEO])
    with pytest.raises(drive.DriveError):
        api.call(bundle.remove, api.temp, [OTHER_VIDEO])
    api.owned[api.nested] = [replace(SIDECAR, id="555")]
    with pytest.raises(drive.DriveError):
        api.call(bundle.remove, api.nested, [SIDECAR])
    api.read_error = True
    with pytest.raises(drive.DriveError):
        api.call(bundle.remove, api.nested, [SIDECAR])
    assert not api.writes and not api.approved


def test_bounded_directory_scan_rejects_excess_and_repeated_ids(api, monkeypatch):
    api.shared()
    monkeypatch.setattr(drive, "MAX_ITEMS", 3)
    with pytest.raises(drive.DriveError, match="limit"):
        api.call(bundle.tree, api.temp)
    monkeypatch.setattr(drive, "MAX_ITEMS", 500)
    api.owned[api.nested] = [OTHER_VIDEO]
    with pytest.raises(drive.DriveError, match="invalid"):
        api.call(bundle.tree, api.temp)
    assert not api.writes


def test_quark_missing_explicit_parent_cannot_authorize_removal(monkeypatch):
    api = Stage("quark")
    api.shared()
    api.owned[api.nested] = [SIDECAR]
    original = api.directory

    def stale(parent):
        data = original(parent).json()
        data["data"]["list"][0].pop("pdir_fid")
        return httpx2.Response(200, json=data)

    monkeypatch.setattr(api, "directory", stale)
    monkeypatch.setattr(drive, "_client", api.client)
    with pytest.raises(drive.DriveError, match="destination"):
        api.call(bundle.remove, api.nested, [SIDECAR])
    assert not api.writes and not api.approved


def test_baidu_unrelated_folder_refused_before_access(monkeypatch):
    api = Stage("baidu")
    api.owned["/临时/其他"] = [SIDECAR]
    monkeypatch.setattr(drive, "_client", api.client)
    with pytest.raises(drive.DriveError, match="destination"):
        api.call(bundle.remove, "/临时/其他", [SIDECAR])
    assert not api.writes and not api.approved
