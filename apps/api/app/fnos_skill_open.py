"""Baidu xpan and 115 Open file operations on a single administrator grant.

The organizer binds and revalidates both directories, checks for conflicts before
writing and confirms arrival after copying. No fallback to move, rename or retry.
"""
import asyncio
import json
import re
from contextlib import asynccontextmanager
from time import monotonic

import httpx2
from fastapi import HTTPException

from . import cloud_oauth as oauth, fnos_drive, webdav
from .fnos_skill_types import Entry, SkillError
from .transfer_types import name_key, root_names

_BAIDU = "https://pan.baidu.com/rest/2.0/xpan/file"
_OPEN = "https://proapi.115.com/open/"
_REFRESH = "https://passportapi.115.com/open/refreshToken"
_ACCESS = {"115": "access_token", "baidu": "AccessToken"}
_PAGE, _LIMIT = 200, 20_000
_LOGIN = "网盘授权不可用，请检查应用权限并重新扫码。"
_READ = "未能完整读取网盘目录，请检查目录内容和读取权限。"
_CREATE = "未能确认新建网盘目录，请核对目录和写入权限。"
_COPY = "未能确认网盘复制，请先检查副本，避免重复提交。"
_LARGE = "目录超过 20000 项，请选择较小的子目录。"
_next_115 = 0.0


async def _pace_115():
    # A deployment has one 115 grant. Reserve a start time before yielding so a
    # folder picker and a batch share the same budget across separate clients.
    global _next_115
    now = monotonic()
    slot = max(now, _next_115)
    _next_115 = slot + 0.5
    if slot > now:
        await asyncio.sleep(slot - now)


async def refresh(drive: str, auth: dict) -> dict:
    """Grant rotation is separate from file operations. The caller persists both tokens together."""
    try:
        fields = {"refresh_token": oauth._field(auth, "refresh_token", oauth._TOKEN.pattern)}
        if drive == "115":
            data = oauth._data_115(await oauth._request(_REFRESH, fields))
        elif drive == "baidu":
            fields.update(grant_type="refresh_token", client_id=oauth._field(auth, "client_id"),
                          client_secret=oauth._field(auth, "client_secret"))
            data = await oauth._request(oauth._TOKEN_BAIDU, fields)
            if data.get("error") or "scope" in data and "netdisk" not in re.split(r"[, ]+", data["scope"]):
                raise SkillError(_LOGIN)
        else:
            raise SkillError(_LOGIN)
        result = dict(auth)
        result[_ACCESS[drive]] = oauth._field(data, "access_token", oauth._TOKEN.pattern)
        result["refresh_token"] = oauth._field(data, "refresh_token", oauth._TOKEN.pattern)
        result.pop("_expires_in", None)
        ttl = data.get("expires_in")
        if type(ttl) is int and ttl > 0:
            result["_expires_in"] = ttl
        return result
    except (HTTPException, AttributeError, TypeError):
        raise SkillError(_LOGIN) from None


@asynccontextmanager
async def _session(drive, auth, error):
    # Baidu's xpan API puts the access token in the URL. Suppress HTTP client tracing.
    private = fnos_drive._private.set(True)
    try:
        if drive not in _ACCESS or not isinstance(auth, dict):
            raise SkillError(_LOGIN)
        token = oauth._field(auth, _ACCESS[drive], oauth._TOKEN.pattern)
        async with asyncio.timeout(30), fnos_drive._client() as client:
            if drive == "115":
                client.headers["Authorization"] = "Bearer " + token
            else:
                client.params = {"access_token": token}
            yield client
    except HTTPException:
        raise SkillError(_LOGIN) from None
    except (OSError, ValueError, TypeError, KeyError, RecursionError, httpx2.HTTPError, httpx2.InvalidURL):
        raise SkillError(error) from None
    finally:
        fnos_drive._private.reset(private)


async def _request(client, route, params=None, data=None):
    method = "POST" if data else "GET"
    if route:
        await _pace_115()
    async with client.stream(method, _OPEN + route if route else _BAIDU, params=params, data=data) as response:
        if response.status_code in (401, 403):
            raise SkillError(_LOGIN)
        if response.status_code == 429:
            raise SkillError("网盘请求频繁，请稍后核对目录和副本。")
        if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
            raise ValueError
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > 2 * 1024 * 1024:
                raise ValueError
    result = json.loads(body)
    if not isinstance(result, dict) or result.get("error"):
        raise ValueError
    if route:
        if result.get("state") is not True or result.get("code", 0) or result.get("errno", 0):
            if result.get("code") == 99 or str(result.get("code")).startswith("401"):
                raise SkillError(_LOGIN)
            raise ValueError
    elif result.get("errno") in (-6, 110, 111):
        raise SkillError(_LOGIN)
    elif str(result.get("errno")) != "0":
        raise ValueError
    return result


def _number(value):
    if not re.fullmatch(r"0|[1-9][0-9]{0,19}", str(value)):
        raise ValueError
    return int(value)


def _id(value):
    if not _number(value):
        raise ValueError
    return str(value)


def _name(value):
    if not root_names([value]) or value.rstrip(". ") != value or len(value) > 255:
        raise ValueError
    return value


def _path(value):
    if not isinstance(value, str) or not value.startswith("/") or len(value) > 1000:
        raise ValueError
    for part in value[1:].split("/"):
        _name(part)
    return value


def _row(drive, parent, item):
    if not isinstance(item, dict):
        raise ValueError
    if drive == "115":
        fid, name, kind = _id(item["fid"]), _name(item["fn"]), _number(item["fc"])
        if str(item["pid"]) != parent or fid == parent or kind > 1 or str(item.get("aid", 1)) != "1":
            raise ValueError
        return Entry(fid, name, kind == 0, _number(item["fs"]) if kind else 0)
    name, folder = _name(item["server_filename"]), _number(item["isdir"])
    if folder > 1 or _path(item["path"]) != parent.rstrip("/") + "/" + name:
        raise ValueError
    # Baidu operations address paths. A same-size replacement at that exact
    # path must still invalidate a previously selected file or directory.
    return Entry(item["path"], name, bool(folder), 0 if folder else _number(item["size"]),
                 identity=_id(item["fs_id"]))


async def listing(drive: str, auth: dict, parent: str) -> list[Entry]:
    async with _session(drive, auth, _READ) as client:
        if drive == "115" and parent != "0":
            _id(parent)
        if drive == "baidu" and parent != "/":
            _path(parent)
        entries, seen, names = [], set(), set()
        total = None
        for offset in range(0, _LIMIT + 1, _PAGE):
            if drive == "115":
                result = await _request(client, "ufile/files", {
                    "cid": parent, "show_dir": 1, "cur": 1, "offset": offset, "limit": _PAGE,
                    "custom_order": 1, "o": "file_name", "asc": 1,
                })
                count = _number(result["count"])
                if (str(result["cid"]) != parent or _number(result["offset"]) != offset
                        or total is not None and count != total):
                    raise ValueError
                total, rows = count, result["data"]
            else:
                result = await _request(client, "", {
                    "method": "list", "dir": parent, "start": offset, "limit": _PAGE, "order": "name",
                })
                rows = result["list"]
            if not isinstance(rows, list) or len(rows) > _PAGE:
                raise ValueError
            if offset + len(rows) > _LIMIT or total is not None and total > _LIMIT:
                raise SkillError(_LARGE)
            for item in rows:
                entry = _row(drive, parent, item)
                identity = entry.identity or entry.id
                if identity in seen or name_key(entry.name) in names:
                    raise ValueError
                seen.add(identity)
                names.add(name_key(entry.name))
                entries.append(entry)
            if total is not None:
                if len(entries) > total or len(rows) < _PAGE and len(entries) != total:
                    raise ValueError
                if len(entries) == total:
                    return entries
            elif len(rows) < _PAGE:
                if result.get("has_more"):
                    raise ValueError
                return entries
        raise SkillError(_LARGE)


async def mkdir(drive: str, auth: dict, parent: str, name: str) -> str:
    async with _session(drive, auth, _CREATE) as client:
        _name(name)
        if drive == "115":
            result = await _request(client, "folder/add", data={"pid": _id(parent), "file_name": name})
            info = result["data"]
            if (not isinstance(info, dict) or info["file_name"] != name or _id(info["file_id"]) == parent
                    or str(info.get("pid", parent)) != parent):
                raise ValueError
            return str(info["file_id"])
        path = _path(_path(parent) + "/" + name)
        result = await _request(client, "", {"method": "create"}, {"path": path, "isdir": 1, "rtype": 0})
        if result["path"] != path or _number(result["isdir"]) != 1 or not _number(result["fs_id"]):
            raise ValueError
        return path


async def copy(drive: str, auth: dict, source: Entry, destination: str, name: str) -> None:
    async with _session(drive, auth, _COPY) as client:
        if (not isinstance(source, Entry) or source.folder is not False or not _number(source.size)
                or not _name(name).lower().endswith(webdav.VIDEO)
                or _name(source.name).lower().rsplit(".", 1)[-1] != name.lower().rsplit(".", 1)[-1]):
            raise ValueError
        if drive == "115":
            if name != source.name or _id(source.id) == _id(destination):
                raise ValueError
            await _request(client, "ufile/copy", data={"file_id": source.id, "pid": destination, "no_dupli": 1})
            return
        if (_path(source.id).rsplit("/", 1)[-1] != source.name
                or name_key(source.id.rsplit("/", 1)[0]) == name_key(_path(destination))):
            raise ValueError
        item = {"path": source.id, "dest": destination, "newname": name, "ondup": "fail"}
        result = await _request(client, "", {"method": "filemanager", "opera": "copy"}, {
            "async": 0, "ondup": "fail", "filelist": json.dumps([item], ensure_ascii=False),
        })
        info = result["info"]
        if (result.get("taskid") or not isinstance(info, list) or len(info) != 1 or not isinstance(info[0], dict)
                or _number(info[0]["errno"]) != 0):
            raise ValueError
