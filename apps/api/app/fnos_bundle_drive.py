"""Bounded account/share manifests and individual guarded changes for fnOS staging.

Callers bind a private task directory to its parent and durable ID, determine the
approved manifest and independently verify every change. No write is retried here.
"""
import json
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath

from . import fnos_drive as drive, transfer_115 as pan, transfer_baidu as baidu, transfer_quark as quark
from .fnos_drive import DriveError
from .fnos_sources import _VIDEO
from .transfer_types import Account, Drive, Share, name_key, root_names

_TASK = re.compile(r"fnos-[a-f0-9]{32}")


@dataclass(frozen=True, repr=False)
class Entry:
    id: str
    path: str
    size: int
    digest: str = ""
    folder: bool = False


@asynccontextmanager
async def _session(provider, account, share=None):
    try:
        async with drive._session(provider, account, share) as session:
            yield session
    except (KeyError, TypeError, AttributeError, IndexError):
        raise DriveError("service") from None


def _identifier(provider, value):
    if provider == "quark":
        if isinstance(value, str) and value.strip("0") and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value):
            return value
    elif re.fullmatch(r"[1-9][0-9]{0,19}", str(value)):
        return str(value)
    raise DriveError("invalid")


def _directory(provider, parent):
    if not isinstance(parent, str) or (provider == "baidu" and not drive._path(parent)):
        raise DriveError("destination")
    if provider != "baidu":
        _identifier(provider, parent)


def _staging(provider, account, parent, *, task=False):
    _directory(provider, parent)
    dest = name_key(account.destination)
    path = name_key(parent)
    if (dest == path or provider == "baidu" and
            (path.startswith(dest + "/") or dest.startswith(path + "/"))):
        raise DriveError("destination")
    if task and provider == "baidu" and not any(_TASK.fullmatch(part) for part in parent.split("/")[2:]):
        raise DriveError("destination")


def _authorize(before_write):
    if before_write() is not True:
        raise DriveError("invalid")


async def _read(session, parent, share=None):
    """One page set. Keep the source directory and transfer tokens only in memory."""
    if parent or not share:
        _directory(session.drive, parent)
    if session.drive == "quark" and not share:
        # For staging, a row with no explicit parent must not authorize a change.
        items = await quark._listing(session.client, "/file/sort", {"pdir_fid": parent, "_fetch_sub_dirs": 0})
        if any(item.get("pdir_fid") != parent for item in items.values()):
            raise DriveError("destination")
        rows = [drive._Entry(fid, item["file_name"], drive._quark_folder(item), drive._size(item.get("size")),
                             drive._digest(item.get("md5")), fid) for fid, item in items.items()]
    else:
        rows = await session.listing(parent, share)
    if len(rows) > drive.MAX_ITEMS:
        raise DriveError("limit")
    if rows and not root_names(row.name for row in rows):
        raise DriveError("invalid")
    seen = set()
    for row in rows:
        _identifier(session.drive, row.id)
        if (row.id in seen or row.id == parent or len(row.name) > 255
                or row.name.rstrip(". ") != row.name or not row.folder and not row.size):
            raise DriveError("invalid")
        seen.add(row.id)
    return rows


def _entry(row, prefix=""):
    return Entry(row.id, prefix + row.name, 0 if row.folder else row.size,
                 "" if row.folder else row.digest, row.folder)


async def _walk(session, parent, share=None):
    directories = [(parent, "")]
    roots = []
    seen = {parent}
    result = []
    for directory, prefix in directories:
        rows = await _read(session, directory, share)
        if not prefix:
            roots = rows
        for row in rows:
            if row.id in seen:
                raise DriveError("invalid")
            seen.add(row.id)
            entry = _entry(row, prefix)
            if len(entry.path) > 512 or len(result) >= drive.MAX_ITEMS:
                raise DriveError("limit")
            if row.folder:
                if len(directories) > drive.MAX_FOLDERS or prefix.count("/") >= drive.MAX_DEPTH:
                    raise DriveError("limit")
                directories.append((row.directory, entry.path + "/"))
            result.append(entry)
    return result, roots


async def _share(session, share):
    if not share:
        raise DriveError("invalid")
    if session.drive == "quark":
        token = await quark._request(session.client, "/share/sharepage/token", body={
            "pwd_id": share.share_id, "passcode": share.code,
        })
        session.token = quark._token(token["data"].get("stoken"))
    elif session.drive == "baidu":
        session.headers["Referer"] = baidu._ORIGIN + "/s/" + share.share_id
        session.token, session.share_id, session.owner = await baidu._metadata(session.client, share, session.headers)
    entries, roots = await _walk(session, "", share)
    if not any(not item.folder for item in entries):
        raise DriveError("empty")
    return entries, roots


async def manifest(provider: Drive, account: Account, share: Share) -> list[Entry]:
    async with _session(provider, account, share) as session:
        entries, _ = await _share(session, share)
        return entries


async def listing(provider: Drive, account: Account, parent: str) -> list[Entry]:
    async with _session(provider, account) as session:
        return [_entry(row) for row in await _read(session, parent)]


async def tree(provider: Drive, account: Account, parent: str) -> list[Entry]:
    async with _session(provider, account) as session:
        entries, _ = await _walk(session, parent)
        return entries


def _conflict(rows, name):
    if any(name_key(row.name) == name_key(name) for row in rows):
        raise DriveError("conflict")


async def _pan(session, path, data):
    return await pan._checked(await session.client.post(pan.API + path, headers=session.headers, data=data))


async def _baidu(session, path, params, data):
    result = await baidu._data(await session.client.post(
        baidu._ORIGIN + path, headers=session.headers,
        params={**baidu._WEB, "bdstoken": session.token, **params}, data=data,
    ))
    if result["errno"]:
        raise DriveError("service")
    return result


async def mkdir(provider: Drive, account: Account, parent: str, name: str, *, before_write) -> str:
    _staging(provider, account, parent)
    if not isinstance(name, str) or not _TASK.fullmatch(name):
        raise DriveError("destination")
    async with _session(provider, account) as session:
        rows = await _read(session, parent)
        _conflict(rows, name)
        if provider == "115":
            _authorize(before_write)
            result = await _pan(session, "/files/add", {"pid": parent, "cname": name})
            identifier = result.get("cid", result.get("file_id"))
            if (result.get("cname", name) != name or result.get("file_name", name) != name
                    or str(result.get("file_id", identifier)) != str(identifier)):
                raise DriveError("conflict")
        elif provider == "quark":
            _authorize(before_write)
            result = await quark._request(session.client, "/file", body={
                "dir_init_lock": False, "dir_path": "", "file_name": name, "pdir_fid": parent,
            })
            info = result["data"]
            if info.get("pdir_fid", parent) != parent or info.get("file_name", name) != name:
                raise DriveError("conflict")
            identifier = info["fid"]
        else:
            path = parent + "/" + name
            _directory(provider, path)
            _authorize(before_write)
            result = await _baidu(session, "/api/create", {"a": "commit"},
                                  {"path": path, "isdir": 1, "block_list": "[]"})
            if result.get("path") != path or result.get("isdir") not in (1, "1"):
                raise DriveError("conflict")
            identifier = result["fs_id"]
        folder = _identifier(provider, identifier)
        if folder in (parent, account.destination) or any(r.id == folder for r in rows):
            raise DriveError("conflict")
        return folder


def _same(actual, expected):
    if len(actual) != len(expected) or set(actual) != set(expected):
        raise DriveError("invalid")


async def submit(provider: Drive, account: Account, share: Share, dest: str, expected: list[Entry], *, before_write):
    """Check every member, but submit only the top-level IDs, exactly once."""
    _staging(provider, account, dest, task=True)
    async with _session(provider, account, share) as session:
        entries, roots = await _share(session, share)
        _same(entries, expected)
        if await _read(session, dest):
            raise DriveError("conflict")
        ids = [row.id for row in roots]
        if provider == "115":
            _authorize(before_write)
            await _pan(session, "/share/receive", {
                "share_code": share.share_id, "receive_code": share.code, "file_id": ",".join(ids), "cid": dest,
            })
        elif provider == "quark":
            tokens = [quark._token(row.token) for row in roots]
            _authorize(before_write)
            result = await quark._request(session.client, "/share/sharepage/save",
                                          params={"app": "clouddrive"}, body={
                "pwd_id": share.share_id, "stoken": session.token, "pdir_fid": "0", "scene": "link",
                "fid_list": ids, "fid_token_list": tokens, "to_pdir_fid": dest, "pdir_save_all": False,
            })
            quark._identifier(result["data"].get("task_id"))
        else:
            _authorize(before_write)
            result = await _baidu(session, "/share/transfer", {
                "shareid": session.share_id, "from": session.owner, "ondup": "fail", "async": 1,
            }, {"fsidlist": json.dumps([int(fid) for fid in ids]), "path": dest})
            expected_names = tuple(row.name for row in roots)
            receipt = baidu._outcome(result, dest, len(ids), expected_names)
            if receipt.status not in ("submitted", "saved") or set(receipt.roots) != set(expected_names):
                raise DriveError(receipt.reason)


async def _locate(session, account, temp, file):
    """Resolve an unambiguous file relative to the task directory, never a client path."""
    provider = session.drive
    _staging(provider, account, temp, task=True)
    parts = file.path.split("/")
    if (file.folder or PurePosixPath(file.path).suffix.lower() not in _VIDEO
            or len(parts) > drive.MAX_DEPTH + 1 or len(file.path) > 512
            or any(not root_names([part]) for part in parts)):
        raise DriveError("invalid")
    parent = temp
    visited = set()
    for index, name in enumerate(parts):
        if parent in visited:
            raise DriveError("invalid")
        visited.add(parent)
        rows = await _read(session, parent)
        current = next((row for row in rows if row.name == name), None)
        if current is None:
            raise DriveError("invalid")
        if index == len(parts) - 1:
            if _entry(current, file.path[:-len(name)]) != file or file.id in visited:
                raise DriveError("invalid")
            return parent, name, rows
        if not current.folder:
            raise DriveError("invalid")
        parent = current.directory
        _staging(provider, account, parent)
    raise DriveError("invalid")


async def _change(session, operation, ids, *, paths=None, new_name=""):
    if session.drive == "115":
        if operation == "rename":
            await _pan(session, "/files/batch_rename", {f"files_new_name[{ids[0]}]": new_name})
        else:
            data = {f"fid[{i}]": fid for i, fid in enumerate(ids)}
            if operation == "move":
                data["pid"] = session.dest
            await _pan(session, "/files/move" if operation == "move" else "/rb/delete", data)
    elif session.drive == "quark":
        body = {"action_type": 1, "exclude_fids": [], "filelist": ids}
        if operation == "move":
            body["to_pdir_fid"] = session.dest
        elif operation == "rename":
            body = {"fid": ids[0], "file_name": new_name}
        await quark._request(session.client, "/file/" + operation, body=body)
    else:
        # Baidu's web file manager is path-based. Call only after checking the current
        # listing against the expected stable IDs and metadata in this same session.
        changes = paths if operation == "delete" else [{"path": paths[0], "newname": new_name}]
        if operation == "move":
            changes[0]["dest"] = session.dest
        result = await _baidu(session, "/api/filemanager", {"opera": operation, "ondup": "fail", "async": 0},
                              {"filelist": json.dumps(changes, ensure_ascii=False)})
        if any(row.get("errno", 0) != 0 for row in result.get("info", [])):
            raise DriveError("service")


async def rename(provider: Drive, account: Account, temp: str, file: Entry, new_name: str, *, before_write):
    if (not root_names([new_name]) or len(new_name) > 255
            or PurePosixPath(new_name).suffix.lower() != PurePosixPath(file.path).suffix.lower()):
        raise DriveError("invalid")
    async with _session(provider, account) as session:
        parent, name, rows = await _locate(session, account, temp, file)
        _conflict(rows, new_name)
        _authorize(before_write)
        await _change(session, "rename", [file.id], paths=[parent + "/" + name], new_name=new_name)


async def move(provider: Drive, account: Account, temp: str, file: Entry, *, before_write):
    async with _session(provider, account) as session:
        existing = await _read(session, account.destination)
        if any(row.id == file.id for row in existing):
            raise DriveError("conflict")
        parent, name, _ = await _locate(session, account, temp, file)
        _conflict(existing, name)
        _authorize(before_write)
        await _change(session, "move", [file.id], paths=[parent + "/" + name], new_name=name)


async def remove(provider: Drive, account: Account, parent: str, entries: list[Entry], *,
                 before_write, siblings: list[Entry] | None = None):
    """Recycle one known batch of files or empty directories; never clear a tree."""
    if not entries or not root_names(item.path for item in entries):
        raise DriveError("invalid")
    deleting_task = len(entries) == 1 and entries[0].folder and _TASK.fullmatch(entries[0].path)
    _staging(provider, account, parent, task=not deleting_task)
    async with _session(provider, account) as session:
        expected = [*entries, *(siblings or ())]
        rows = await _read(session, parent)
        _same([_entry(r) for r in rows], expected)
        by_id = {r.id: r for r in rows}
        for item in entries:
            if item.folder:
                directory = by_id[item.id].directory
                _staging(provider, account, directory)
                if await _read(session, directory):
                    raise DriveError("conflict")
        if any(item.folder for item in entries):
            _same([_entry(r) for r in await _read(session, parent)], expected)
        _authorize(before_write)
        await _change(session, "delete", [item.id for item in entries],
                      paths=[parent + "/" + item.path for item in entries])
